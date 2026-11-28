const path = require("path");

const interpreter =
  process.platform === "win32"
    ? path.join(__dirname, "venv", "Scripts", "python.exe")
    : path.join(__dirname, "venv", "bin", "python");

module.exports = {
  apps: [
    {
      name: "wk-llm",
      script: "main.py",
      cwd: __dirname,
      interpreter,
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
