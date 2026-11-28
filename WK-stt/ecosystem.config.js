const path = require("path");

const interpreter =
  process.platform === "win32"
    ? path.join(__dirname, "venv", "Scripts", "python.exe")
    : path.join(__dirname, "venv", "bin", "python");

module.exports = {
  apps: [
    {
      name: "wk-stt",
      script: "main.py",
      cwd: __dirname,
      interpreter,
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
