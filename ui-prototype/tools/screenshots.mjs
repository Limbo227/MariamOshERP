// Takes a PNG of every prototype screen at 1440px and 1024px.
// Usage (from ui-prototype/tools):  npm install  &&  npm run shots
// Optional: node screenshots.mjs 05 09   -> only screens whose file name starts with these numbers.
import { chromium } from "playwright-core";
import { existsSync, mkdirSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const index = pathToFileURL(join(root, "index.html")).href;
const outDir = join(root, "screenshots");

export const SHOTS = [
  ["01-glavnaya-direktor", "dashboard?role=director"],
  ["02-stol-operatora", "home?role=operator"],
  ["03-stol-kassira", "home?role=cashier"],
  ["04-stol-tekhnologa-planshet", "home?role=tech"],
  ["05-svod-pshenitsy", "svod?role=operator"],
  ["06-spetsifikatsiya-kartochka", "spec/sp3?role=operator"],
  ["07-spetsifikatsiya-novaya", "spec-new?role=operator"],
  ["08-postavki-zhurnal", "shipments?role=priemshik"],
  ["09-postavka-priemka-vagonov", "shipment/47?role=priemshik"],
  ["10-oplata-postavshchiku", "pay-supplier?role=operator"],
  ["11-dolgi-postavshchikam", "supplier-debts?role=operator"],
  ["12-laboratoriya-analizy-vagonov", "lab?role=lab"],
  ["13-analiz-vagona-planshet", "lab-wagon/94051233?role=lab"],
  ["14-kontrol-kachestva-muki", "lab-flour?role=lab"],
  ["15-vypusk-za-den-planshet", "prod-day?role=tech"],
  ["16-ostatki-na-konets-dnya-planshet", "prod-day?role=tech&tab=count"],
  ["17-vyhod-muki-za-mesyats", "prod-month?role=tech"],
  ["18-prodazha-novaya", "sale-new?role=cashier"],
  ["19-prodazhi-zhurnal", "sales?role=cashier"],
  ["20-nakladnaya", `waybill/${encodeURIComponent("РН-000412")}?role=cashier`],
  ["21-pokupateli-i-dolgi", "customers?role=cashier"],
  ["22-tseny", "prices?role=director"],
  ["23-kassovaya-kniga", "cash?role=cashier"],
  ["24-kassa-rashod", "cash-doc?role=cashier&tab=out"],
  ["25-bank-vypiska", "bank?role=accountant"],
  ["26-sklad-ostatki", "stock?role=director"],
  ["27-nomenklatura", "products?role=operator"],
  ["28-polzovateli-i-prava", "users?role=admin"],
  ["29-net-dostupa-primer", "bank?role=tech"],
];

function findChromium() {
  // Use the browser Playwright already keeps in the user cache, whatever its revision.
  const cache = join(process.env.LOCALAPPDATA || join(homedir(), "AppData", "Local"), "ms-playwright");
  if (!existsSync(cache)) return undefined;
  const dirs = readdirSync(cache).filter((d) => /^chromium-\d+$/.test(d)).sort().reverse();
  for (const d of dirs) {
    const exe = join(cache, d, "chrome-win64", "chrome.exe");
    if (existsSync(exe)) return exe;
  }
  return undefined;
}

const only = process.argv.slice(2);
const list = only.length ? SHOTS.filter(([name]) => only.some((p) => name.startsWith(p))) : SHOTS;
const widths = [
  { w: 1440, h: 900, dir: outDir },
  { w: 1024, h: 768, dir: join(outDir, "1024") },
];

let browser;
try {
  browser = await chromium.launch();
} catch {
  const exe = findChromium();
  if (!exe) throw new Error("Chromium not found. Run: npx playwright-core install chromium");
  browser = await chromium.launch({ executablePath: exe });
}

const problems = [];
for (const size of widths) {
  mkdirSync(size.dir, { recursive: true });
  const page = await browser.newPage({ viewport: { width: size.w, height: size.h }, deviceScaleFactor: 1 });
  page.on("pageerror", (e) => problems.push(`${size.w}px: page error: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`${size.w}px: console: ${m.text()}`); });
  for (const [name, hash] of list) {
    await page.goto(`${index}#/${hash}`);
    await page.waitForSelector("#page");
    await page.waitForTimeout(150);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    if (overflow > 1) problems.push(`${size.w}px ${name}: page scrolls sideways by ${overflow}px`);
    const err = await page.$(".alert.bad >> text=Ошибка экрана");
    if (err) problems.push(`${size.w}px ${name}: screen render error`);
    await page.screenshot({ path: join(size.dir, `${name}.png`), fullPage: true });
    process.stdout.write(`${size.w} ${name}\n`);
  }
  await page.close();
}
await browser.close();

if (problems.length) {
  console.log("\nProblems:\n" + problems.join("\n"));
  process.exitCode = 1;
} else {
  console.log(`\nDone: ${list.length} screens × ${widths.length} widths, no errors, no sideways scroll.`);
}
