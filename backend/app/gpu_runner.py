"""GPU runner: executes training jobs in the background on THIS node's devices.

Run one per machine that owns GPUs:  python -m app.gpu_runner
* Hardware is detected, not assumed: `nvidia-smi` lists the real GPUs (kind=cuda). When none are found the runner
  registers RUNNER_CPU_SLOTS explicitly-labelled CPU execution slots (kind=cpu) so the queue still works on a laptop
  or CI machine - the UI shows the device kind, nothing pretends to be a GPU.
* Isolation per job: own process group (start_new_session), CUDA_VISIBLE_DEVICES restricted to the claimed device
  indices, private working directory, lowered CPU priority (nice 10), 1 BLAS thread, and rlimits (CPU seconds,
  address space for CPU jobs, file size, open files). The web API never runs training code, so interactive users
  are unaffected by long jobs.
* Monitoring: progress/metrics files written by the program + the tail of its log are copied into the database each
  tick; the job lease is renewed; GPU utilisation comes from nvidia-smi.
* Safe with several runners: claims are CAS + unique device allocation (see app/gpu.py).
"""
import json, logging, os, resource, shlex, signal, subprocess, sys, time
from datetime import timedelta
from pathlib import Path
from sqlalchemy import select
from .config import settings
from .db import SessionLocal
from .main import init_db, setup_logging
from .models import GpuDevice, TrainingJob, utcnow
from . import gpu

log = logging.getLogger("gpu_runner")
TRAINING_DIR = Path(__file__).resolve().parent / "training"
_stop = False


def detect_gpus() -> list[dict]:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if out.returncode != 0:
        return []
    gpus = []
    for line in out.stdout.strip().splitlines():
        idx, name, mem = [x.strip() for x in line.split(",")]
        gpus.append({"index": int(idx), "name": name, "memory_mb": int(float(mem))})
    return gpus


def gpu_usage() -> dict:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,utilization.gpu,memory.used",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
        return {int(a): (float(b), int(float(c))) for a, b, c in
                (map(str.strip, l.split(",")) for l in out.stdout.strip().splitlines())}
    except Exception:
        return {}


def register_devices(db, node) -> list[GpuDevice]:
    found = detect_gpus()
    specs = [("cuda", g["index"], g["name"], g["memory_mb"]) for g in found]
    if not specs and settings.runner_cpu_slots > 0:
        specs = [("cpu", i, f"CPU execution slot {i} (no GPU on {node})", 0) for i in range(settings.runner_cpu_slots)]
    now = utcnow()
    out = []
    for kind, idx, name, mem in specs:
        d = db.scalar(select(GpuDevice).where(GpuDevice.node == node, GpuDevice.kind == kind,
                                              GpuDevice.device_index == idx))
        if d is None:
            d = GpuDevice(node=node, kind=kind, device_index=idx, name=name, memory_mb=mem)
            db.add(d)
        if d.status != "maintenance":
            d.status = "online"
        d.name, d.memory_mb, d.last_seen_at = name, mem, now
        out.append(d)
    db.commit()
    log.info("runner %s registered %d device(s): %s", node, len(out), [d.name for d in out])
    return out


def _limits(job: TrainingJob, kind: str):
    def apply():
        os.nice(10)
        cpu = job.max_runtime_minutes * 60 + 30
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 30, 1 << 30))
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, 256))
        if kind == "cpu":            # CUDA reserves huge virtual ranges, so RLIMIT_AS only for CPU jobs
            mem = (job.memory_mb + 512) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    return apply


class Runner:
    def __init__(self, node=None):
        self.node = node or settings.runner_node
        self.procs = {}                       # job_id -> (Popen, job_dir, log_file)
        self.base = Path(settings.job_data_dir).resolve()
        self.base.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ start
    def spawn(self, db, job: TrainingJob, devices: list[GpuDevice]):
        jd = self.base / f"job-{job.id}-a{job.attempts}"
        jd.mkdir(parents=True, exist_ok=True)
        (jd / "params.json").write_text(json.dumps(job.params))
        if job.template == "custom":
            cmd = shlex.split(job.command)
        else:
            cmd = [sys.executable, str(TRAINING_DIR / f"{job.template}.py"), "--params", str(jd / "params.json"),
                   "--out", str(jd)]
        kind = devices[0].kind
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(jd), "PYTHONUNBUFFERED": "1",
               "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
               "RTS_JOB_ID": str(job.id), "RTS_DEVICE_KIND": kind,
               "CUDA_VISIBLE_DEVICES": ",".join(str(d.device_index) for d in devices) if kind == "cuda" else ""}
        logf = open(jd / "output.log", "ab")
        logf.write(f"[runner] node={self.node} devices={[d.name for d in devices]} cmd={' '.join(cmd)}\n".encode())
        logf.flush()
        try:
            p = subprocess.Popen(cmd, cwd=jd, env=env, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 start_new_session=True, preexec_fn=_limits(job, kind))
        except Exception as e:
            logf.close()
            gpu.finish_job(db, job, "failed", error=f"could not start: {e}")
            db.commit()
            return
        job.pid = p.pid
        db.commit()
        self.procs[job.id] = (p, jd, logf)
        log.info("job %s started pid=%s on %s", job.id, p.pid, [d.name for d in devices])

    def schedule(self, db, now):
        pol = gpu.get_policy(db)
        free = gpu.free_devices(db, self.node)
        if not free:
            return
        running = {}
        for sid, in db.execute(select(TrainingJob.student_id).where(TrainingJob.status == "running")).all():
            running[sid] = running.get(sid, 0) + 1
        for job in gpu.fair_queue(db, now):
            if not free:
                break
            if running.get(job.student_id, 0) >= pol["gpu_max_running_per_student"]:
                continue
            if job.gpus_requested > len(free):
                continue                       # gang scheduling: all devices or wait (smaller jobs may go first)
            devs = free[:job.gpus_requested]
            if gpu.claim_job(db, job, self.node, devs, now, settings.job_lease_seconds):
                free = free[job.gpus_requested:]
                running[job.student_id] = running.get(job.student_id, 0) + 1
                self.spawn(db, job, devs)

    # ------------------------------------------------------------ monitor
    @staticmethod
    def _read_json(path):
        try:
            return json.loads(path.read_text())
        except Exception:
            return None

    @staticmethod
    def _tail(path, n=6000):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - n))
                return f.read().decode(errors="replace")
        except Exception:
            return ""

    def _kill(self, p):
        try:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(5)
        except ProcessLookupError:
            pass

    def monitor(self, db, now):
        usage = gpu_usage()
        for d in db.scalars(select(GpuDevice).where(GpuDevice.node == self.node)):
            d.last_seen_at = now
            if d.status == "offline":
                d.status = "online"
            if d.kind == "cuda" and d.device_index in usage:
                d.utilization, d.memory_used_mb = usage[d.device_index]
            elif d.kind == "cpu":
                d.utilization = 100.0 if any(d.id in (db.get(TrainingJob, j).device_ids or [])
                                             for j in self.procs) else 0.0
        for job_id, (p, jd, logf) in list(self.procs.items()):
            job = db.get(TrainingJob, job_id)
            db.refresh(job)
            prog = self._read_json(jd / "progress.json")
            if prog:
                job.progress = float(prog.get("progress", job.progress))
                job.metrics = {**(job.metrics or {}), **{k: v for k, v in prog.items() if k != "progress"}}
            job.log_tail = self._tail(jd / "output.log")
            job.heartbeat_at = now
            job.lease_until = now + timedelta(seconds=settings.job_lease_seconds)
            rc = p.poll()
            if rc is None and job.cancel_requested:
                self._kill(p)
                rc = "cancelled"
            elif rc is None and job.started_at and (now - job.started_at).total_seconds() > job.max_runtime_minutes * 60:
                self._kill(p)
                rc = "timeout"
            if rc is None:
                continue
            logf.close()
            job.log_tail = self._tail(jd / "output.log")
            final = self._read_json(jd / "metrics.json")
            if final:
                job.metrics = {**(job.metrics or {}), **final}
            if rc == "cancelled":
                gpu.finish_job(db, job, "cancelled", error="cancelled while running", now=now)
            elif rc == "timeout":
                gpu.finish_job(db, job, "timeout", error=f"exceeded {job.max_runtime_minutes} min", now=now)
            elif rc == 0:
                gpu.finish_job(db, job, "succeeded", exit_code=0, now=now)
            else:
                gpu.finish_job(db, job, "failed", exit_code=rc, error=f"exit code {rc}; see log", now=now)
            del self.procs[job_id]
        db.commit()

    def recover_own(self, db):
        """Jobs this node was running before a restart have no process handle any more: kill leftovers, requeue."""
        for job in db.scalars(select(TrainingJob).where(TrainingJob.node == self.node,
                                                        TrainingJob.status == "running")):
            if job.id in self.procs:
                continue
            if job.pid:
                try:
                    os.killpg(job.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            job.lease_until = utcnow()        # let gpu.recover_stale requeue it right now
        db.commit()
        gpu.recover_stale(db, utcnow() + timedelta(seconds=1))
        db.commit()

    def tick(self, db):
        now = utcnow()
        self.monitor(db, now)
        gpu.recover_stale(db, now)
        db.commit()
        self.schedule(db, now)

    def shutdown(self):
        for job_id, (p, jd, logf) in list(self.procs.items()):
            log.info("stopping job %s on shutdown (it will be requeued)", job_id)
            self._kill(p)
            logf.close()
        with SessionLocal() as db:
            for job_id in self.procs:
                job = db.get(TrainingJob, job_id)
                if job and job.status == "running":
                    job.lease_until = utcnow()
            db.commit()
            gpu.recover_stale(db, utcnow() + timedelta(seconds=1))
            db.commit()


def main():
    setup_logging()
    init_db()
    signal.signal(signal.SIGTERM, lambda *a: globals().__setitem__("_stop", True))
    signal.signal(signal.SIGINT, lambda *a: globals().__setitem__("_stop", True))
    r = Runner()
    with SessionLocal() as db:
        devs = register_devices(db, r.node)
        if not devs:
            log.warning("no GPU detected and RUNNER_CPU_SLOTS=0: this runner has nothing to execute on")
        r.recover_own(db)
    while not _stop:
        try:
            with SessionLocal() as db:
                r.tick(db)
        except Exception:
            log.exception("runner tick failed")
        time.sleep(settings.runner_poll_seconds)
    r.shutdown()
    log.info("runner stopped")


if __name__ == "__main__":
    main()
