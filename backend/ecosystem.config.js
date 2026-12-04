module.exports = { apps: [
    {
        name: "flask-api",
        script: "app.py",
        interpreter: "python",
        args: "--runserver",
        instances: 2, // Safe number of workers for API
        exec_mode: "cluster",
        watch: false,
        max_memory_restart: "1G", // Protects against OOM
        env: {
            NODE_ENV: "production",
        }
    },
    {
        name: "celery-worker",
        script: "venv/bin/celery",
        args: "-A celery_app.celery worker --loglevel=info -P gevent -c 2 -Q default,celery --hostname=hbd-default@%h",
        interpreter: "none",
        instances: 1,
        watch: false,
        kill_timeout: 600000,
        max_memory_restart: "1G",
        env: { NODE_ENV: "production" }
    },
    {
        name: "celery-news-worker",
        script: "venv/bin/celery",
        args: "-A celery_app.celery worker --loglevel=info -P gevent -c 2 -Q fast_news --hostname=hbd-fast_news@%h",
        interpreter: "none",
        instances: 1,
        watch: false,
        kill_timeout: 600000,
        max_memory_restart: "1G",
        env: { NODE_ENV: "production" }
    },
    {
        name: "celery-commerce-worker",
        script: "venv/bin/celery",
        args: "-A celery_app.celery worker --loglevel=info -P gevent -c 2 -Q quick_commerce --hostname=hbd-quick_commerce@%h",
        interpreter: "none",
        instances: 1,
        watch: false,
        kill_timeout: 600000,
        max_memory_restart: "1G",
        env: { NODE_ENV: "production" }
    },
    {
        name: "celery-heavy-worker",
        script: "venv/bin/celery",
        args: "-A celery_app.celery worker --loglevel=info -P gevent -c 1 -Q heavy_ingestion --hostname=hbd-heavy_ingestion@%h",
        interpreter: "none",
        instances: 1,
        watch: false,
        kill_timeout: 600000,
        max_memory_restart: "1G",
        env: { NODE_ENV: "production" }
    },
    {
        name: "beat",
        script: "venv/bin/celery",
        args: "-A celery_app.celery beat --loglevel=info --scheduler celery_scheduler:VerifiedScheduler --schedule /tmp/hbd-beat-schedule --pidfile /tmp/hbd-beat.pid",
        interpreter: "none",
        instances: 1,
        watch: false,
        kill_timeout: 10000,
        env: { NODE_ENV: "production" }
    },
    {
        name: "gdrive-orchestrator",
        script: "worker_etl.py",
        interpreter: "python",
        instances: 1, // MUST BE 1. Do not scale this, it scans the drive
        watch: false,
        max_memory_restart: "500M",
        env: {
            NODE_ENV: "production",
        }
    }
] };
