// Keep the local build within the memory budget of the shared preview host.
module.exports = { outputFileTracingRoot: __dirname, experimental: { cpus: 1 } };
