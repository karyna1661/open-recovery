// Playwright, from this folder or from the global npm folder: npm i playwright && npx playwright install chromium
const path = require("path");
module.exports = (() => { try { return require("playwright"); } catch { return require(path.join(require("child_process").execSync("npm root -g").toString().trim(), "playwright")); } })();
