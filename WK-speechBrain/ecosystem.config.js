module.exports = {
  apps: [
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
    }
  ]
};
