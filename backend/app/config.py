import os


class Settings:
    database_url = os.getenv("DATABASE_URL", "sqlite:///./rts.db")
    jwt_secret = os.getenv("JWT_SECRET", "dev-secret-change-me")
    jwt_ttl_minutes = int(os.getenv("JWT_TTL_MINUTES", "720"))
    admin_email = os.getenv("ADMIN_EMAIL", "admin@example.edu")
    admin_password = os.getenv("ADMIN_PASSWORD", "admin12345")
    db_pool_size = int(os.getenv("DB_POOL_SIZE", "5"))
    db_max_overflow = int(os.getenv("DB_MAX_OVERFLOW", "5"))
    worker_poll_seconds = float(os.getenv("WORKER_POLL_SECONDS", "2"))
    round_lease_seconds = int(os.getenv("ROUND_LEASE_SECONDS", "60"))
    redis_url = os.getenv("REDIS_URL", "")             # empty = Redis disabled (PostgreSQL only)
    auto_create_tables = os.getenv("AUTO_CREATE_TABLES", "true").lower() == "true"
    rate_limit_per_min = int(os.getenv("RATE_LIMIT_PER_MIN", "30"))
    frontend_dist = os.getenv("FRONTEND_DIST", "")
    # GPU runner (app.gpu_runner)
    runner_node = os.getenv("RUNNER_NODE", "") or __import__("socket").gethostname()
    runner_cpu_slots = int(os.getenv("RUNNER_CPU_SLOTS", "0"))   # >0: register N CPU execution slots if no GPU found
    runner_poll_seconds = float(os.getenv("RUNNER_POLL_SECONDS", "2"))
    job_data_dir = os.getenv("JOB_DATA_DIR", "./jobdata")
    job_lease_seconds = int(os.getenv("JOB_LEASE_SECONDS", "60"))
    scheduler_lease_seconds = int(os.getenv("SCHEDULER_LEASE_SECONDS", "120"))


settings = Settings()

# Admin-editable policy (stored in system_config, these are the defaults)
DEFAULT_POLICY = {
    "ranking_policy": "lexicographic",   # or "numeric"
    "first_time_quota": 0.2,             # fraction of capacity reserved
    "fairness_window_rounds": 0,         # 0 = unlimited history
    "round_interval_minutes": 1440,
    "lottery_seed": 42,
    "exchange_deadline_hours": 2,        # no exchange this close to slot start
    "exchange_max_per_student": 3,
    "exchange_max_cycle_len": 4,
    "team_max_size": 5,
    "allow_partial_team_allocation": False,  # admin opt-in: seat as many members as fit (default all-or-nothing)
    "aging_threshold_rounds": 0,             # 0 = off. >0: students with this many consecutive failures get protection
    "offer_window_minutes": 0,           # 0 = allocate released slot immediately
    "confirmation_enabled": False,       # pre-session attendance confirmation
    "confirmation_lead_hours": 24,       # ask this long before slot start
    "confirmation_window_hours": 4,      # time to answer
    "grace_minutes": 60,                 # at-risk grace before any release
    "release_unconfirmed": False,        # institutional policy: only then are bookings released
    # numeric policy weights: P_i = w_missed*U + w_consecutive*W + w_failures*A + w_aging*aged
    "weight_missed_previous": 100,
    "weight_consecutive_failures": 10,
    "weight_total_failures": 5,
    "weight_aging": 50,
    # booking rules (direct seat booking, TeamSync direct bookings, request submission)
    "direct_booking_enabled": True,      # students may book a free seat instantly (first come) ...
    "direct_booking_respect_queue": True,  # ... but never a seat that waiting round requests ranking this slot need
    "max_active_bookings_per_student": 6,
    "max_booking_hours_per_week": 20,
    "booking_horizon_days": 30,          # how far ahead a direct booking may be made
    "cancellation_deadline_hours": 1,    # students cannot cancel later than this before the start
    "default_slot_minutes": 60,          # used by bulk slot generation
    "checkin_window_minutes": 15,        # check-in opens this long before the start
    # TeamSync nearby seats
    "team_seat_adjacency": 8,            # 8 = king moves (diagonal counts), 4 = orthogonal only
    "team_nearby_max_distance": 2.5,     # fallback "nearby" mode: max euclidean distance between any two seats
    # FlexiSlot
    "exchange_window_days": 7,           # exchange_max_per_student counts exchanges inside this rolling window
    "exchange_proposal_ttl_hours": 24,   # unanswered proposals expire
    # GPU training
    "gpu_max_running_per_student": 1,
    "gpu_max_queued_per_student": 3,
    "gpu_max_gpus_per_job": 2,
    "gpu_max_runtime_minutes": 240,
    "gpu_max_memory_mb": 8192,
    "gpu_allow_custom_commands": False,  # templates only by default (arbitrary code is a security decision)
}
