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
    }
  ]
};
