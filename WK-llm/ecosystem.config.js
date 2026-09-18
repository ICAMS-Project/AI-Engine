module.exports = {
  apps: [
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
    }
  ]
};
