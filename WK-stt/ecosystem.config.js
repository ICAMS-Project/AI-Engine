module.exports = {
  apps: [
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
    }
  ]
};
