"""FlexiSlot: atomic slot exchange. A direct swap is a 2-cycle; a circular exchange is a k-cycle.
Booking i receives the slot of booking i+1 (mod k). Execution swaps slot_id between bookings in
ONE transaction after re-validating everything; version snapshots detect concurrent changes."""
from datetime import timedelta
from sqlalchemy import select, func, update
from .common import DomainError, audit, get_policy, notify
from .models import (Booking, BookingRequest, Exchange, ExchangeHistory, ExchangeListing, LabSlot, utcnow)
from .scheduling import slot_feasible, student_busy_index


def find_cycles(graph: dict, max_len: int = 4) -> list[list]:
    """Enumerate simple directed cycles (length 2..max_len) of graph {node: set(nodes)}.
    Each cycle is reported once, rotated to start at its smallest node.
    Complexity: O(V * d^(max_len-1)) for out-degree d (bounded DFS)."""
    cycles = []

    def dfs(start, node, path):
        for nxt in sorted(graph.get(node, ())):
            if nxt == start and len(path) >= 2:
                cycles.append(list(path))
            elif nxt > start and nxt not in path and len(path) < max_len:
                path.append(nxt)
                dfs(start, nxt, path)
                path.pop()

    for s in sorted(graph):
        dfs(s, s, [s])
    return cycles


def _history_count(db, student_id, window_days=None) -> int:
    """Executed exchanges of this student inside the rolling policy window (0 / None = all time)."""
    q = select(func.count()).select_from(ExchangeHistory).where(ExchangeHistory.student_id == student_id)
    if window_days:
        q = q.where(ExchangeHistory.created_at >= utcnow() - timedelta(days=window_days))
    return db.scalar(q) or 0


def validate_cycle(db, booking_ids, now=None, check_versions=None):
    """Raises DomainError describing the first violated rule."""
    now = now or utcnow()
    pol = get_policy(db)
    if len(booking_ids) < 2 or len(set(booking_ids)) != len(booking_ids):
        raise DomainError("an exchange needs at least two distinct bookings")
    if len(booking_ids) > pol["exchange_max_cycle_len"]:
        raise DomainError("cycle too long")
    bks = {b.id: b for b in db.scalars(select(Booking).where(Booking.id.in_(booking_ids)))}
    if len(bks) != len(booking_ids):
        raise DomainError("booking not found", 404)
    if len({b.student_id for b in bks.values()}) != len(bks):
        raise DomainError("a student may appear only once in an exchange")
    for bid in booking_ids:
        b = bks[bid]
        if b.status != "confirmed":
            raise DomainError(f"booking {bid} is not confirmed")
        if b.team_request_id:
            raise DomainError(f"booking {bid} belongs to a team booking and cannot be exchanged")
        if check_versions and check_versions.get(str(bid)) != b.version:
            raise DomainError(f"booking {bid} changed since the exchange was proposed")
        if b.slot.start_time - now < timedelta(hours=pol["exchange_deadline_hours"]):
            raise DomainError(f"booking {bid} is past the exchange deadline")
        if _history_count(db, b.student_id, pol["exchange_window_days"]) >= pol["exchange_max_per_student"]:
            raise DomainError("exchange frequency limit reached for a participant")
    k = len(booking_ids)
    for i, bid in enumerate(booking_ids):
        me, new_slot = bks[bid], bks[booking_ids[(i + 1) % k]].slot
        req = db.get(BookingRequest, me.request_id) if me.request_id else None
        probe = req or BookingRequest(min_duration_minutes=0, required_equipment="")
        busy = student_busy_index(db, me.student_id, exclude_booking_ids={me.id})
        reason = slot_feasible(new_slot, probe, busy)
        if reason:
            raise DomainError(f"slot incompatible for a participant ({reason})")
        dup = db.scalar(select(Booking.id).where(Booking.student_id == me.student_id,
                        Booking.slot_id == new_slot.id, Booking.status == "confirmed", Booking.id != me.id))
        if dup:
            raise DomainError("participant already holds the target slot")
    return bks


def create_listing(db, student, booking_id, wanted_slot_ids=None):
    b = db.get(Booking, booking_id)
    if not b or b.student_id != student.id:
        raise DomainError("booking not found", 404)
    if b.status != "confirmed":
        raise DomainError("only confirmed bookings can be listed")
    if b.team_request_id or b.team_booking_id:
        raise DomainError("team bookings cannot be exchanged")
    wanted_slot_ids = list(dict.fromkeys(wanted_slot_ids or []))
    if wanted_slot_ids:
        found = set(db.scalars(select(LabSlot.id).where(LabSlot.id.in_(wanted_slot_ids))))
        if found != set(wanted_slot_ids):
            raise DomainError("unknown slot in wanted_slot_ids", 404)
        if b.slot_id in wanted_slot_ids:
            raise DomainError("you already hold that slot")
    lst = db.scalar(select(ExchangeListing).where(ExchangeListing.booking_id == booking_id))
    if lst:
        lst.active, lst.wanted_slot_ids = True, wanted_slot_ids or []
    else:
        lst = ExchangeListing(booking_id=booking_id, student_id=student.id,
                              wanted_slot_ids=wanted_slot_ids or [])
        db.add(lst)
    db.flush()
    audit(db, student.id, "exchange.list", "booking", booking_id)
    return lst


def unlist(db, student, booking_id):
    lst = db.scalar(select(ExchangeListing).where(ExchangeListing.booking_id == booking_id,
                                                  ExchangeListing.student_id == student.id))
    if not lst or not lst.active:
        raise DomainError("listing not found", 404)
    lst.active = False
    audit(db, student.id, "exchange.unlist", "booking", booking_id)
    return lst


def active_listings(db):
    return list(db.scalars(select(ExchangeListing).join(Booking, Booking.id == ExchangeListing.booking_id)
                           .where(ExchangeListing.active.is_(True), Booking.status == "confirmed")))


def _propose(db, student, kind, booking_ids, bks):
    pol = get_policy(db)
    dup = [e for e in db.scalars(select(Exchange).where(Exchange.status == "pending"))
           if sorted(e.booking_ids) == sorted(booking_ids)]
    if dup:
        raise DomainError(f"an identical exchange (#{dup[0].id}) is already awaiting consent", 409)
    ex = Exchange(kind=kind, booking_ids=list(booking_ids), created_by=student.id,
                  snapshot={str(i): bks[i].version for i in booking_ids}, consents=[student.id],
                  expires_at=utcnow() + timedelta(hours=pol["exchange_proposal_ttl_hours"]))
    db.add(ex)
    db.flush()
    for bid in booking_ids:
        if bks[bid].student_id != student.id:
            notify(db, bks[bid].student_id, "exchange_proposed",
                   "A slot exchange involving your booking awaits your consent.", exchange_id=ex.id)
    audit(db, student.id, "exchange.propose", "exchange", ex.id, bookings=list(booking_ids))
    return ex


def request_direct(db, student, my_booking_id, target_booking_id):
    mine = db.get(Booking, my_booking_id)
    if not mine or mine.student_id != student.id:
        raise DomainError("booking not found", 404)
    lst = db.scalar(select(ExchangeListing).where(ExchangeListing.booking_id == target_booking_id,
                                                  ExchangeListing.active.is_(True)))
    if not lst:
        raise DomainError("target booking is not listed for exchange", 404)
    if lst.wanted_slot_ids and mine.slot_id not in lst.wanted_slot_ids:
        raise DomainError("owner does not want your slot")
    bks = validate_cycle(db, [target_booking_id, my_booking_id])
    return _propose(db, student, "direct", [target_booking_id, my_booking_id], bks)


def listing_graph(db):
    """Vertices = listed bookings; edge i->j if owner i accepts slot of j and it is feasible for i."""
    lst = {l.booking_id: l for l in active_listings(db)}
    bks = {b.id: b for b in db.scalars(select(Booking).where(Booking.id.in_(list(lst))))} if lst else {}
    g = {bid: set() for bid in lst}
    for i, li in lst.items():
        for j, lj in lst.items():
            if i == j or bks[i].student_id == bks[j].student_id:
                continue
            if li.wanted_slot_ids and bks[j].slot_id not in li.wanted_slot_ids:
                continue
            g[i].add(j)
    return g


def discover_cycles(db, only_student=None):
    pol = get_policy(db)
    out = []
    for cyc in find_cycles(listing_graph(db), pol["exchange_max_cycle_len"]):
        try:
            bks = validate_cycle(db, cyc)
        except DomainError:
            continue
        if only_student is None or any(bks[b].student_id == only_student.id for b in cyc):
            out.append(cyc)
    return out


def propose_cycle(db, student, booking_ids):
    # edge i -> i+1 must exist in graph (owner i accepts slot of i+1)
    g = listing_graph(db)
    k = len(booking_ids)
    if any(booking_ids[(i + 1) % k] not in g.get(booking_ids[i], ()) for i in range(k)):
        raise DomainError("not a valid cycle in the exchange graph")
    bks = validate_cycle(db, booking_ids)
    if student.id not in {b.student_id for b in bks.values()}:
        raise DomainError("you are not part of this exchange", 403)
    return _propose(db, student, "cycle" if k > 2 else "direct", booking_ids, bks)


def consent(db, student, exchange_id):
    ex = db.scalar(select(Exchange).where(Exchange.id == exchange_id).with_for_update())
    if not ex:
        raise DomainError("exchange not found", 404)
    owners = {b.student_id for b in db.scalars(select(Booking).where(Booking.id.in_(ex.booking_ids)))}
    if student.id not in owners:
        raise DomainError("you are not part of this exchange", 403)
    if ex.status != "pending":
        return ex                       # terminal: report the final state (failed/executed/...) and its reason
    if ex.expires_at and ex.expires_at <= utcnow():
        ex.status, ex.failure_reason, ex.decided_at = "expired", "the proposal expired before everyone consented", utcnow()
        return ex
    if student.id not in ex.consents:
        ex.consents = ex.consents + [student.id]
    if set(ex.consents) >= owners:
        return execute(db, ex)
    return ex


def _participants(db, ex):
    return {b.student_id for b in db.scalars(select(Booking).where(Booking.id.in_(ex.booking_ids)))}


def reject(db, student, exchange_id):
    ex = db.scalar(select(Exchange).where(Exchange.id == exchange_id).with_for_update())
    if not ex or ex.status != "pending":
        raise DomainError("pending exchange not found", 404)
    owners = _participants(db, ex)
    if student.id not in owners:
        raise DomainError("you are not part of this exchange", 403)
    ex.status, ex.decided_at = "rejected", utcnow()
    ex.failure_reason = "a participant declined"
    for sid in owners - {student.id}:
        notify(db, sid, "exchange_rejected", "A slot exchange you were part of was declined.", exchange_id=ex.id)
    audit(db, student.id, "exchange.reject", "exchange", ex.id)
    return ex


def cancel(db, student, exchange_id):
    """The proposer withdraws a pending proposal."""
    ex = db.scalar(select(Exchange).where(Exchange.id == exchange_id).with_for_update())
    if not ex or ex.status != "pending":
        raise DomainError("pending exchange not found", 404)
    if ex.created_by != student.id:
        raise DomainError("only the proposer can cancel this exchange", 403)
    ex.status, ex.decided_at, ex.failure_reason = "cancelled", utcnow(), "withdrawn by the proposer"
    for sid in _participants(db, ex) - {student.id}:
        notify(db, sid, "exchange_cancelled", "A slot exchange proposal was withdrawn.", exchange_id=ex.id)
    audit(db, student.id, "exchange.cancel", "exchange", ex.id)
    return ex


def expire_exchanges(db, now=None) -> int:
    now = now or utcnow()
    n = 0
    for ex in db.scalars(select(Exchange).where(Exchange.status == "pending", Exchange.expires_at.is_not(None),
                                                Exchange.expires_at <= now)):
        ex.status, ex.decided_at = "expired", now
        ex.failure_reason = "the proposal expired before everyone consented"
        for sid in _participants(db, ex):
            notify(db, sid, "exchange_expired", "A slot exchange proposal expired.", exchange_id=ex.id)
        n += 1
    return n


def execute(db, ex: Exchange):
    """All-or-nothing. Locks bookings in id order (deadlock-free), re-validates, then rotates slots.
    If invalid, the exchange is marked failed and NO booking is modified."""
    ids = sorted(ex.booking_ids)
    list(db.scalars(select(Booking).where(Booking.id.in_(ids)).order_by(Booking.id).with_for_update()))
    try:
        bks = validate_cycle(db, ex.booking_ids, check_versions=ex.snapshot)
    except DomainError as e:
        ex.status, ex.failure_reason = "failed", e.message
        audit(db, None, "exchange.failed", "exchange", ex.id, reason=e.message)
        return ex
    k = len(ex.booking_ids)
    old = {bid: (bks[bid].slot_id, bks[bid].seat_id) for bid in ex.booking_ids}
    new = {bid: old[ex.booking_ids[(i + 1) % k]] for i, bid in enumerate(ex.booking_ids)}
    # phase 1: CAS on version (guards against concurrent writers even without row locks) and free the seats,
    # phase 2: move each booking to the (slot, seat) of its successor. Two phases keep the unique
    # (slot_id, seat_id) index satisfied after every single statement.
    for bid in ex.booking_ids:
        res = db.execute(update(Booking).where(Booking.id == bid, Booking.version == bks[bid].version,
                         Booking.status == "confirmed").values(seat_id=None, version=Booking.version + 1))
        if res.rowcount != 1:
            raise DomainError("concurrent modification; exchange aborted", 409)
    for bid in ex.booking_ids:
        db.execute(update(Booking).where(Booking.id == bid).values(slot_id=new[bid][0], seat_id=new[bid][1]))
    for bid in ex.booking_ids:
        db.refresh(bks[bid])
    old = {bid: v[0] for bid, v in old.items()}
    new = {bid: v[0] for bid, v in new.items()}
    for bid in ex.booking_ids:
        db.add(ExchangeHistory(exchange_id=ex.id, student_id=bks[bid].student_id, booking_id=bid,
                               old_slot_id=old[bid], new_slot_id=new[bid]))
        notify(db, bks[bid].student_id, "exchange_executed", "Your slot exchange was completed.",
               exchange_id=ex.id, new_slot_id=new[bid])
    for l in db.scalars(select(ExchangeListing).where(ExchangeListing.booking_id.in_(ex.booking_ids))):
        l.active = False
    ex.status, ex.decided_at = "executed", utcnow()
    for other in db.scalars(select(Exchange).where(Exchange.status == "pending", Exchange.id != ex.id)):
        if set(other.booking_ids) & set(ex.booking_ids):
            other.status, other.decided_at = "failed", utcnow()
            other.failure_reason = "a booking in this proposal was exchanged in another executed exchange"
    audit(db, None, "exchange.executed", "exchange", ex.id, bookings=ex.booking_ids)
    return ex
