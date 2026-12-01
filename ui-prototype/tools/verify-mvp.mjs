// Walks the new MVP screens of the running app and saves a screenshot of each.
// Usage: node verify-mvp.mjs <base url> <out dir> <bank statement file>
// Run it only against a copy database: it creates a cash desk, an expense and posts statement lines.
import { chromium } from "playwright-core";
import { existsSync, mkdirSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const [base, outDir, statement] = process.argv.slice(2);
mkdirSync(outDir, { recursive: true });

function chrome() {
  const cache = join(homedir(), "AppData", "Local", "ms-playwright");
  if (!existsSync(cache)) return undefined;
  for (const d of readdirSync(cache).filter((n) => n.startsWith("chromium")).sort().reverse()) {
    const exe = join(cache, d, "chrome-win64", "chrome.exe");
    if (existsSync(exe)) return exe;
  }
  return undefined;
}

const browser = await chromium.launch({ executablePath: chrome() });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const problems = [];
page.on("pageerror", (e) => problems.push(`JS: ${e.message}`));
page.on("dialog", (d) => d.accept());

async function shot(name) {
  await page.screenshot({ path: join(outDir, `${name}.png`), fullPage: true });
}
async function open(path, name) {
  const response = await page.goto(base + path);
  const status = response ? response.status() : 0;
  if (status >= 400) problems.push(`${status} ${path}`);
  if (name) await shot(name);
  return status;
}
async function flash() {
  return (await page.locator("[role=status], .messages, [data-messages]").allInnerTexts().catch(() => [])).join(" | ");
}

await open("/login/");
await page.fill("input[name=username]", "admin");
await page.fill("input[name=password]", "123");
await Promise.all([page.waitForNavigation(), page.click("button[type=submit], form button")]);

// A cash desk, if the copy has none.
await open("/cash/");
if (!(await page.content()).includes("Касса KGS")) {
  await open("/accounts/new/CASH/");
  await page.fill("input[name=name]", "Касса KGS");
  await Promise.all([page.waitForNavigation(), page.click("form button.btn-primary, form button[type=submit]")]);
}

// Expense by article from the cash desk, then the cash book.
await open("/finance/expenses/new/", "01-expense-form");
await page.selectOption("select[name=article]", { label: "ГСМ" });
await page.fill("input[name=amount]", "12500");
await page.fill("input[name=counterparty]", "АЗС");
await Promise.all([page.waitForNavigation(), page.click("form button.btn-primary")]);
console.log("after expense:", page.url(), await flash());
await shot("02-cash-book-after-expense");

// Bank statement of the som account.
await open("/finance/bank-statements/", "03-bank-empty");
await page.selectOption("form[enctype] select[name=account]", { label: "МБанк KGS — KGS" });
await page.setInputFiles("input[name=file]", statement);
await Promise.all([page.waitForNavigation(), page.click("form[enctype] button.btn-primary")]);
console.log("after upload:", page.url(), await flash());
await shot("04-bank-loaded");
const before = await page.locator("tbody tr").count();
const post = page.locator("form[action$='post-suggested/'] button");
if (await post.count()) {
  await Promise.all([page.waitForNavigation(), post.click()]);
  console.log("after post suggested:", await flash());
}
await shot("05-bank-after-post");
console.log("rows before/after:", before, await page.locator("tbody tr").count());

for (const [path, name] of [
  ["/", "06-dashboard"],
  ["/finance/cash-book/", "07-cash-book"],
  ["/finance/accountable/", "08-accountable"],
  ["/finance/accountable/issue/", "09-accountable-issue"],
  ["/sales/customers/", "10-customer-debts"],
  ["/finance/customer/", "11-customer-receipt"],
  ["/lab/", "12-lab-wagons"],
  ["/lab/flour/", "13-lab-flour"],
  ["/sales/new/", "14-sale-form"],
  ["/shipments/", "15-shipments"],
]) {
  await open(path, name);
}
// The first shipment page and its passport form.
await open("/shipments/");
const link = page.locator("a[href*='/shipments/']").filter({ hasText: /^\d+$|Поставка/ }).first();
const href = (await page.locator("tr[data-href*='/shipments/']").first().getAttribute("data-href")) || (await link.getAttribute("href"));
if (href) {
  await open(href, "16-shipment-detail");
  const id = href.match(/(\d+)/)[1];
  await open(`/lab/shipments/${id}/passport/`, "17-passport-form");
}
console.log(problems.length ? "PROBLEMS:\n" + problems.join("\n") : "no problems");
await browser.close();
