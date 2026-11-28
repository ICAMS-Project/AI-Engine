module.exports = {
  apps: [
    {
      name: "wk-payannote",
      script: "main.py",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-payannote",
      interpreter: "./venv/bin/python",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "4G",
      env: {
        PYTHONUNBUFFERED: "1"
      }
    },
    {
      name: "wk-speechbrain",
      script: "main.py",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-speechBrain",
      interpreter: "./venv/bin/python",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "4G",
      env: {
        PYTHONUNBUFFERED: "1"
      }
    },
    {
      name: "wk-stt",
      script: "main.py",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-stt",
      interpreter: "./venv/bin/python",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "4G",
      env: {
        PYTHONUNBUFFERED: "1",
        KMP_DUPLICATE_LIB_OK: "TRUE"
      }
    },
    {
      name: "wk-llm",
      script: "main.py",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-llm",
      interpreter: "./venv/bin/python",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "2G",
      env: {
        PYTHONUNBUFFERED: "1"
      }
    },
    {
      name: "wk-tran-embedding",
      script: "main.py",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-tran-embedding",
      interpreter: "./venv/bin/python",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "4G",
      env: {
        PYTHONUNBUFFERED: "1"
      }
    },
    {
      name: "wk-log-gateway",
      script: "server.js",
      cwd: "/Users/tanhuynh/Documents/ai-woker/WK-log-gateway",
      instances: 1,
      autorestart: true,
      watch: false,
      max_memory_restart: "512M",
      env: {
        NODE_ENV: "production"
      }
    }
  ]
};

