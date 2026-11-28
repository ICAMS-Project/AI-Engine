const path = require("path");

function venvPython(workerDir) {
  return process.platform === "win32"
    ? path.join(__dirname, workerDir, "venv", "Scripts", "python.exe")
    : path.join(__dirname, workerDir, "venv", "bin", "python");
}

module.exports = {
  apps: [
    {
      name: "wk-payannote",
      script: "main.py",
      cwd: path.join(__dirname, "WK-payannote"),
      interpreter: venvPython("WK-payannote"),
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
      cwd: path.join(__dirname, "WK-speechBrain"),
      interpreter: venvPython("WK-speechBrain"),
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
      cwd: path.join(__dirname, "WK-stt"),
      interpreter: venvPython("WK-stt"),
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
      cwd: path.join(__dirname, "WK-llm"),
      interpreter: venvPython("WK-llm"),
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
      cwd: path.join(__dirname, "WK-tran-embedding"),
      interpreter: venvPython("WK-tran-embedding"),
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
      cwd: path.join(__dirname, "WK-log-gateway"),
      instances: 1,
      exec_mode: "fork",
      autorestart: true,
      watch: false,
      max_memory_restart: "512M",
      env: {
        NODE_ENV: "production"
      }
    }
  ]
};
