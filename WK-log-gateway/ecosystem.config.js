module.exports = {
  apps: [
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
