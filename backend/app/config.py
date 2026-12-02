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
}
