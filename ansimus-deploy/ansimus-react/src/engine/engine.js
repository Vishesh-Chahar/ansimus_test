/* AnsimusAi engine.
   History (D) and the baseline (BASE) are loaded from the backend (/cxo/series, /cxo/baseline); nothing is generated here.
   The scenario rules and narrative tables below are still local and are being moved to the backend step by step. */
let CO = [""];
let D = [];
let BASE = null;
export const getD = () => D;
export function setData(rows) { D = rows; CO = [rows[0].Company]; }
export function setBaseline(b) { BASE = b; }
export const hasData = () => D.length > 0 && BASE != null;
  var H = 3;                                   /* months simulated forward */
  var NAVY = "#0B1F6B", BLUE = "#1766C2", ORANGE = "#C2570C", GREY = "#9AA4B5", GREEN = "#1F7A4D";

  var LEV = {
    hold: { creep: 0 },                                  /* the rise in the cost to make stops */
    steel: { cost: -0.016, creep: 0.25 },                /* 4% off steel, about 40% of cost, and future rises capped */
    opsBoth: { creep: 0, cost: -0.016 },
    second: { cost: -0.012, creep: 0.4 },                /* part of the steel volume at 7% less */
    admin: { gaCreep: 0 },                               /* admin stops growing as a share of revenue */
    price: { price: 0.03, vol: -0.01 },                  /* 3% price rise, 1% volume lost */
    retention: { sm: 200, nrr: 2, nps: 2 },              /* ₹600k over three months, two points of retention */
    interviews: { nrr: 1.5, nps: 6, opex: 40 },
    costFirst: { creep: 0, cost: -0.016, gaCreep: 0 },
    joint: { creep: 0, cost: -0.016, gaCreep: 0, sm: 200, opex: 40, nrr: 2.5, nps: 7 }
  };
  /* What each move takes. Illustrative. In a live account the leadership team supplies these. */
  var REQ = {
    base: { who: [], people: "Nobody is asked to change anything.", process: "The business runs as it does today.", tech: "Nothing new is needed.", first: "Now", effort: "None", giveup: "" },
    hold: { who: ["Production manager", "Shift supervisors"], people: "The production manager and two shift supervisors, about a day a week each.", process: "A weekly scrap and overtime review. Overtime is approved by the production manager.", tech: "Scrap and overtime recorded by line. Production records are not a pipeline source yet.", first: "4 weeks", effort: "Medium", giveup: "Overtime is how the plant meets delivery dates today. Holding it risks late orders until scheduling improves." },
    steel: { who: ["Purchasing lead", "Finance Director"], people: "The purchasing lead, with the Finance Director for the negotiation.", process: "Terms reopened with two suppliers. An index clause added at renewal.", tech: "Spend by supplier and category. The ledger totals exist but are not mapped yet.", first: "6 to 8 weeks", effort: "Medium", giveup: "A harder conversation with the two suppliers the plant depends on most." },
    opsBoth: { who: ["Production manager", "Shift supervisors", "Purchasing lead", "Finance Director"], people: "The production manager, two supervisors and the purchasing lead, with the Finance Director for the negotiation.", process: "A weekly scrap and overtime review, and supplier terms reopened in the same quarter.", tech: "Scrap and overtime by line, and spend by supplier. Neither is in the pipeline yet.", first: "4 weeks for the plant, 6 to 8 for steel", effort: "High", giveup: "The operations team carries two programmes at once. Nothing else new starts this quarter." },
    second: { who: ["Purchasing lead", "Quality engineer"], people: "The purchasing lead and a quality engineer for qualification.", process: "Supplier qualification and trial batches. A second set of delivery terms to manage.", tech: "Supplier lead times and quality results. There is no purchase-order feed yet.", first: "10 to 12 weeks", effort: "High", giveup: "Longer lead times reach customer delivery dates while sentiment is already falling." },
    admin: { who: ["Finance Director", "Department heads"], people: "The Finance Director and each department head.", process: "A hold on new admin roles and contracts. Exceptions are signed by the Managing Director.", tech: "Admin cost by line. This is available from the ledger roll-up today.", first: "At once", effort: "Low", giveup: "Planned roles are delayed, including any hire for data and reporting." },
    price: { who: ["Commercial Director", "Sales team"], people: "The Commercial Director and the sales team.", process: "A new price list and a round of customer conversations.", tech: "Price and volume by product. Neither is in the pipeline.", first: "4 weeks", effort: "Medium", giveup: "A second rise in one year, put to customers whose sentiment is already falling." },
    retention: { who: ["Sales team", "Finance analyst"], people: "The sales team, with the finance analyst to set and track the offer.", process: "Volume-linked pricing on repeat orders, with a start and an end date.", tech: "Revenue by account to measure it. That is not in the pipeline yet.", first: "8 weeks", effort: "Medium", giveup: "₹600k and three months of sales time that cannot go to new accounts." },
    interviews: { who: ["Customer service lead", "Sales team"], people: "The customer service lead and two account managers.", process: "Ten structured interviews, then one fix agreed with Operations.", tech: "A survey feed and revenue by account. Neither is connected.", first: "3 weeks to a finding", effort: "Low", giveup: "Three weeks pass before any larger retention spend is committed." },
    newCust: { who: ["Sales team"], people: "The sales team.", process: "A trade show and an outbound campaign.", tech: "Lead and channel data. It is not in the backend.", first: "10 to 12 weeks", effort: "Medium", giveup: "The same ₹600k cannot go to existing accounts, where it pays back sooner." },
    costFirst: { who: ["Production manager", "Shift supervisors", "Purchasing lead", "Finance Director", "Department heads"], people: "Operations, Purchasing and Finance. The commercial team is left free.", process: "The scrap and overtime review, the supplier negotiation and the hold on admin, all in one quarter.", tech: "Cost by line, by supplier and by admin heading. Only the last is available today.", first: "Admin at once, the plant in 4 weeks, steel in 6 to 8", effort: "High", giveup: "The customer leak carries on for another quarter." },
    joint: { who: ["Production manager", "Shift supervisors", "Purchasing lead", "Finance Director", "Department heads", "Sales team", "Finance analyst", "Customer service lead"], people: "Every team at once. The Finance Director and the sales team are each needed by two moves.", process: "Five programmes in one quarter, each with its own owner and review.", tech: "Every feed named on the other screens. Most are not connected yet.", first: "Admin at once. The rest over 3 to 8 weeks", effort: "Very high", giveup: "Operating income is lower in the first quarter, because the retention spend lands before its return." }
  };
  /* What a move does to the other functions. Shown to the owner as information. The decision stays with the owner. */
  function outbound(k, r, base) {
    var fin = "Operating income " + sg(r.oi - base.oi, rs) + " a month by " + "March.";
    var O = {
      base: [["Every function", "Nothing changes for the others today. The fall reaches every budget next quarter."]],
      hold: [["Commercial", "Less overtime risks late orders until scheduling improves. Late orders feed customer sentiment."], ["Finance", fin]],
      steel: [["Finance", "Needs the Finance Director's time for the negotiation. " + fin], ["Commercial", "No effect on customers."]],
      opsBoth: [["Commercial", "Less overtime risks late orders until scheduling improves."], ["Finance", "Needs the Finance Director's time for the negotiation. " + fin]],
      second: [["Commercial", "Lead time rises from 18 to 28 days. Delivery dates slip while sentiment is already falling."], ["Finance", fin]],
      price: [["Commercial", "A second rise in one year has to be put to customers by the sales team."], ["Finance", fin]],
      admin: [["Operations", "A planned scheduling role is delayed."], ["Commercial", "A second customer service role would have to wait."]],
      costFirst: [["Operations", "Carries the plant review and the supplier negotiation in one quarter."], ["Commercial", "Nothing changes for customers this quarter. The leak carries on."]],
      joint: [["Operations", "Carries the plant review and the supplier negotiation in one quarter."], ["Commercial", "The sales team runs the retention offer and the interviews together."]],
      interviews: [["Operations", "One fix will be asked of the plant once the cause is known."], ["Finance", "₹40k a month of extra cost. No larger budget is requested yet."]],
      retention: [["Finance", "₹200k a month for three months. " + fin], ["Operations", "More repeat volume through the plant. Overtime pressure rises."]],
      newCust: [["Finance", "₹200k a month for three months, with little return inside the year."], ["Operations", "No change in volume this quarter."]]
    };
    return O[k || "base"] || [];
  }
  function mix(a, b) { var o = {}, k; for (k in a) o[k] = a[k]; for (k in b) o[k] = b[k]; return o; }
  function rowsNow() { try { return D.filter(function (r) { return r.Company == CO[0]; }); } catch (e) { return []; } }
  function n0(v, d) { return v == null || isNaN(v) ? "n/a" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: d || 0, minimumFractionDigits: d || 0 }); }
  function rs(v) { return "₹" + n0(v) + "k"; }
  function pc(v, d) { return n0(v, d == null ? 1 : d) + "%"; }
  function sg(v, fmt) { return (v > 0 ? "+" : v < 0 ? "−" : "") + fmt(Math.abs(v)); }
  function p1(v) { return n0(v, 1); }
  function avg(a) { return a.reduce(function (x, y) { return x + y; }, 0) / (a.length || 1); }
  function diffs(a) { return a.slice(1).map(function (x, i) { return x - a[i]; }); }
  function sd(a) { var m = avg(a); return Math.sqrt(avg(a.map(function (x) { return (x - m) * (x - m); }))) || 0; }
  function mon(p, k) { var a = p.split("-").map(Number), y = a[0], m = a[1] + k; y += Math.floor((m - 1) / 12); m = (m - 1) % 12 + 1; return y + "-" + String(m).padStart(2, "0"); }
  var MN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function nice(p) { var a = p.split("-"); return MN[+a[1] - 1] + " " + a[0]; }
  function esc(s) { return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;"); }
  /* a run stamp: the same inputs always give the same stamp */
  function hash(str) { var h = 2166136261; for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); } return ("0000000" + (h >>> 0).toString(16)).slice(-8).toUpperCase(); }
  function dataSig(B) { return JSON.stringify(B.r.map(function (x) { return [x.Period, Math.round(x.Revenue_000s), Math.round(x.CostOfRevenue_000s), Math.round(x.OperatingIncome_000s), Math.round(x.NRR_pct * 10)]; })); }
  function dataStamp(B) { return "MW-" + B.L.Period.replace("-", "").slice(2) + "-" + hash(dataSig(B)).slice(0, 6); }

  /* ---------- the baseline read from the data ---------- */
  /* Everything here is computed by the backend (GET /cxo/baseline) from the ingested records; this only reshapes it. */
  function read() {
    if (!BASE) throw new Error("Business data has not been loaded from the backend yet");
    var b = BASE, r = rowsNow(), n = b.n, sl = b.slope_per_month, v = b.volatility;
    return {
      r: r, n: n, L: r[n], six: r[Math.max(0, n - 6)],
      cr: b.cost_share_pct, ga: b.admin_share_pct, sm: b.sm_share_pct,
      sc: sl.cost_share, sga: sl.admin_share, ssm: sl.sm_share, sN: sl.nrr,
      g: b.growth_per_month, rdr: b.rd_ratio, k: b.cash_conversion,
      v: { gm: v.gm, om: v.om, oi: v.oi, nrr: v.nrr, rev: v.rev, nps: v.nps },
      nps: b.nps, prodShare: b.production_share_of_margin_fall_pct, stamp: b.stamp
    };
  }

  /* ---------- the simulation: one scenario, h months forward ---------- */
  function run(B, s, h) {
    h = h == null ? H : h; var ph = h / H, L = B.L;
    var revB = L.Revenue_000s * Math.pow(1 + B.g, h) * (1 + (s.nrr || 0) * ph / 100) + (s.newCust || 0) * ph * (L.Revenue_000s / L.Customers) + (s.addRev || 0) * ph;
    var vol = 1 + (s.vol || 0) * ph, price = 1 + (s.price || 0) * ph;
    var rev = revB * vol * price;
    var crH = B.cr[B.n] + h * B.sc * (s.creep == null ? 1 : s.creep);
    var cogs = revB * vol * crH / 100 * (1 + (s.cost || 0) * ph);
    var rev0 = L.Revenue_000s * Math.pow(1 + B.g, h);      /* overheads follow the base revenue path */
    var rd = rev0 * B.rdr;
    var smv = rev0 * (B.sm[B.n] + h * B.ssm) / 100 + (s.sm || 0);
    var gav = rev0 * (B.ga[B.n] + h * B.sga * (s.gaCreep == null ? 1 : s.gaCreep)) / 100;
    var oi = rev - cogs - rd - smv - gav - (s.opex || 0), k = B.nps.length - 1;
    return { rev: rev, cogs: cogs, cr: cogs / rev * 100, gm: (rev - cogs) / rev * 100, oi: oi, om: oi / rev * 100, fcf: oi * B.k, nrr: L.NRR_pct + h * B.sN + (s.nrr || 0) * ph, smPct: smv / rev * 100, gp: rev - cogs,
      nps: B.nps[k] + h * (B.nps[k] - B.nps[k - 6]) / 6 + (s.nps || 0) * ph };
  }
  var CM = { High: 0.6, Medium: 1, Low: 1.6 };
  var WT = { High: 1, Medium: 0.85, Low: 0.5 };      /* ranking weight for confidence */
  function band(B, s, key) { var base = key == "fcf" ? B.v.oi * B.k : B.v[key]; return base * Math.sqrt(H) * CM[s.conf || "Medium"]; }

  /* each team's leading option, and the same options run together with the overlaps netted out */
  function across(B) {
    var base = run(B, {}), parts = [["Operations, the plant", "Hold the cost to make", LEV.hold, 0, "hold"], ["Operations, purchasing", "Reprice the steel supply", LEV.steel, 0, "steel"], ["Finance", "Freeze admin growth", LEV.admin, 0, "admin"], ["Commercial, sales", "Retention offer to existing accounts", LEV.retention, 0, "retention"], ["Commercial, service", "Interview the detractors, then fix the cause", LEV.interviews, 0, "interviews"]];
    var sum = 0; parts.forEach(function (p) { p[3] = run(B, p[2]).oi - base.oi; sum += p[3]; });
    var seen = {}, clash = []; parts.forEach(function (p) { REQ[p[4]].who.forEach(function (w) { (seen[w] = seen[w] || []).push(p[1]); }); });
    for (var w in seen) if (seen[w].length > 1) clash.push([w, seen[w]]);
    return { parts: parts, sum: sum, joint: run(B, LEV.joint).oi - base.oi, clash: clash };
  }
  /* the three decisions on the Managing Director's page */
  function three(B) {
    var base = run(B, {}), a = run(B, LEV.opsBoth), b = run(B, LEV.admin), c = run(B, LEV.interviews);
    return [
      { k: "opsBoth", name: "Hold the cost to make and reprice the steel supply", owner: "Operations", link: "ops.html", sc: a.oi - base.oi, effect: sg(a.oi - base.oi, rs) + " a month", conf: "Medium", rests: "Both act on the cost of revenue. The rise is stopped once and the steel price cut comes on top." },
      { k: "admin", name: "Freeze admin growth until margin recovers", owner: "Finance", link: "finance.html", sc: b.oi - base.oi, effect: sg(b.oi - base.oi, rs) + " a month", conf: "Medium", rests: "Admin has grown from " + pc(B.six.GA_000s / B.six.Revenue_000s * 100) + " to " + pc(B.ga[B.n]) + " of revenue in six months. Most of it is new roles and contracts." },
      { k: "interviews", name: "Interview the detractors before funding a retention offer", owner: "Commercial", link: "commercial.html", sc: c.oi - base.oi, effect: sg(c.rev - base.rev, rs) + " revenue a month", plain: 1, conf: "Low", rests: "Sentiment is falling and the cause is not known. Interviews cost little and decide where the larger budget goes." }];
  }

  /* ---------- listening after the commitment ----------
     Each move needs components put in place across people, process and technology. They come from "What it takes".
     Earned value is the weighted share of those components that is in place. The metrics should then follow.
     AnsimusAi.data pulls the evidence for each component and each metric.
     Everything in SRC, CUES, SAY, DELIV, LEARN and MDX is illustrative. Weeks are counted from the commitment. */
  var WHEN = [0, 2, 6, 13], WLAB = ["Committed", "Week 2", "Week 6", "Quarter end"];
  var FEED = { live: "In the pipeline today", connect: "Feed to connect", own: "Entered in AnsimusAi" };
  var TYPE = { people: "People", process: "Process", tech: "Technology and data", metric: "Metric", side: "Side effect" };
  var COMP = { people: 1, process: 1, tech: 1 };
  /* the sources AnsimusAi.data pulls from: name, state of the feed, how often */
  var SRC = {
    led: ["Tally ledger, monthly close", "live", "Monthly"],
    inv: ["Tally ledger, supplier invoices", "connect", "As posted"],
    po: ["Tally ledger, purchase orders", "connect", "As posted"],
    ord: ["Zoho Books, order book and delivery notes", "connect", "Weekly"],
    acc: ["Zoho Books, orders and quotes by account", "connect", "Weekly"],
    pay: ["Payroll timesheets", "connect", "Weekly"],
    hr: ["Payroll and open requisitions", "connect", "Monthly"],
    prod: ["Production records, scrap and review log", "connect", "Weekly"],
    pur: ["Purchasing folder, meetings and quotes", "connect", "As filed"],
    grn: ["Goods received notes", "connect", "Weekly"],
    svc: ["Customer service log", "connect", "Weekly"],
    sur: ["Survey replies", "connect", "Monthly"],
    offer: ["Price list and offer sheet", "connect", "As filed"],
    itv: ["Interview notes, tagged by reason", "own", "As entered"],
    log: ["Commitments log", "own", "As entered"],
    note: ["The owner's weekly note", "own", "Weekly"]
  };
  /* [type, what it listens for, source, week due, week seen (null = not seen in the quarter), weight, what was found by week, weeks it read against]
     people, process and tech are the components that earn value. metric and side are what should follow. */
  var CUES = {
    hold: [
      ["people", "The production manager and two supervisors have a day a week on it", "pay", 1, 1, 20, { 2: "On the rota from week 1.", 13: "Held through the quarter." }],
      ["process", "The weekly scrap and overtime review is held", "prod", 1, 1, 25, { 2: "Two reviews held. Both have a scrap figure.", 6: "Five of six held.", 13: "Held in eleven of thirteen weeks." }],
      ["process", "Overtime is approved by the production manager", "pay", 2, 2, 20, { 2: "In force from week 2.", 13: "In force." }],
      ["tech", "Scrap and overtime are recorded by line", "prod", 3, 4, 35, { 2: "Two of three lines so far.", 6: "All three lines from week 4, a week late.", 13: "All three lines." }],
      ["metric", "Overtime hours fall week on week", "pay", 3, 3, 0, { 2: "Flat so far.", 6: "Down 14% on December.", 13: "Down 11% on December, after overtime was released for dated orders." }],
      ["metric", "The scrap rate stops rising", "prod", 4, 4, 0, { 6: "Held at the December level for three weeks.", 13: "Held for the quarter." }],
      ["metric", "Cost of revenue stops rising as a share of revenue", "led", 5, 5, 0, { 6: "January is flat on December.", 13: "Flat for three months." }],
      ["side", "Late orders do not rise", "ord", 0, null, 0, { 2: "No change.", 6: "Up from 6 to 11 a week since overtime was held.", 13: "Back to 7 a week after the schedule change in week 8." }, [4, 8]]],
    steel: [
      ["people", "The Finance Director's time is booked for the negotiation", "note", 1, 1, 10, { 2: "Booked for two sessions.", 13: "Both sessions held." }],
      ["process", "Terms are reopened with the first supplier", "pur", 1, 1, 20, { 2: "Met in week 1.", 13: "Met in week 1." }],
      ["process", "Terms are reopened with the second supplier", "pur", 2, 5, 20, { 2: "No meeting is recorded.", 6: "Met in week 5, three weeks late.", 13: "Met in week 5." }],
      ["tech", "Spend is mapped by supplier and category", "inv", 3, 3, 20, { 2: "Mapping under way.", 6: "Mapped for both suppliers.", 13: "Mapped for both suppliers." }],
      ["process", "An index clause is agreed at renewal", "pur", 8, 11, 30, { 6: "Not due until week 8.", 13: "Agreed in week 11, three weeks late." }],
      ["metric", "Revised quotes are in from both suppliers", "pur", 4, 9, 0, { 6: "One is in, at 4% lower. The second is outstanding.", 13: "Both in by week 9, at 4% lower." }],
      ["metric", "The steel price per tonne falls on invoices", "inv", 7, 11, 0, { 6: "Not due until week 7.", 13: "First lower-priced invoice in week 11, four weeks later than simulated." }],
      ["side", "Deliveries from the two suppliers do not slip", "grn", 0, null, 0, { 2: "No change.", 6: "No change.", 13: "No change." }]],
    admin: [
      ["people", "Each department head has agreed the hold", "note", 1, 1, 30, { 2: "All four agreed in week 1.", 13: "All four agreed." }],
      ["process", "Exceptions go to the Managing Director for signature", "hr", 1, 1, 30, { 2: "One exception requested and routed.", 6: "One exception waiting for a decision.", 13: "One exception signed in week 8." }],
      ["tech", "Admin cost is reported by line each month", "led", 5, 5, 40, { 2: "The first report is due at the January close.", 6: "Reported for January.", 13: "Reported each month." }],
      ["metric", "No new admin roles or contracts are opened", "po", 2, 2, 0, { 2: "None opened.", 6: "None. One software renewal, at the old price.", 13: "One role released as an exception in week 8." }],
      ["metric", "Admin cost stops growing as a share of revenue", "led", 5, 5, 0, { 6: "January is flat on December.", 13: "Flat for three months." }],
      ["side", "The delayed scheduling role does not hold up Operations", "note", 0, null, 0, { 2: "No issue raised.", 6: "Arjun notes that the scheduling gap is slowing the overtime fix.", 13: "The role was released as an exception in week 8." }, [5, 8]]],
    interviews: [
      ["people", "The service lead and two account managers are freed to interview", "svc", 1, 1, 15, { 2: "Freed from week 1.", 13: "Freed for five weeks." }],
      ["process", "Ten structured interviews are held", "svc", 3, 5, 25, { 2: "Four held. Six are booked or being chased.", 6: "All ten held by week 5.", 13: "All ten held." }],
      ["process", "One fix is agreed with Operations", "log", 4, 8, 30, { 6: "Not agreed yet. The cause sits in the plant schedule.", 13: "Agreed in week 8. Overtime is released for dated orders." }],
      ["tech", "The survey feed is connected", "sur", 8, 10, 30, { 6: "Not due until week 8. Replies are keyed in by hand.", 13: "Connected in week 10." }],
      ["metric", "One cause is named in most interviews", "itv", 3, 2, 0, { 2: "Three of the first four name late delivery. None names service.", 6: "Eight of ten name late delivery.", 13: "Eight of ten name late delivery." }],
      ["metric", "Net Promoter Score stops falling", "sur", 8, 12, 0, { 6: "Not due until week 8. January replies are flat.", 13: "Flat from week 12. It is not rising yet." }],
      ["side", "Complaints about delivery do not rise", "svc", 0, null, 0, { 2: "No change.", 6: "Rising since week 4.", 13: "Falling since week 9." }, [4, 9]]],
    retention: [
      ["process", "Offer terms are set, with a start and an end date", "offer", 2, 2, 25, { 2: "Set and signed off.", 13: "Set and signed off." }],
      ["people", "The finance analyst is tracking the offer", "note", 2, 2, 15, { 2: "Tracking from week 2.", 13: "Tracked through the quarter." }],
      ["people", "Sales time is set aside to reach all 30 accounts", "note", 4, null, 30, { 6: "Time found for 14 of 30 accounts.", 13: "19 of 30 reached." }],
      ["tech", "Revenue is reported by account", "acc", 4, 6, 30, { 6: "Reported from week 6, two weeks late.", 13: "Reported by account." }],
      ["metric", "Repeat orders rise on the offered accounts", "acc", 8, 9, 0, { 13: "Up on the accounts that took the offer." }],
      ["metric", "Net revenue retention turns up", "led", 9, null, 0, { 13: "Up one point. Two were simulated." }],
      ["side", "Overtime does not rise with the extra volume", "pay", 0, null, 0, { 2: "No change.", 6: "No change.", 13: "No change." }]],
    task: [
      ["process", "The task is recorded as done", "note", 2, 2, 100, { 2: "Recorded as done.", 13: "Recorded as done." }]]
  };
  var MOVE = { hold: ["Hold the cost to make", "Arjun"], steel: ["Reprice the steel supply", "Arjun"], admin: ["Freeze admin growth", "Kavita"], interviews: ["Interview the detractors, then fix the cause", "Anita"], retention: ["Retention offer to existing accounts", "Anita"], task: ["The task", ""] };
  var PARTS = { opsBoth: ["hold", "steel"], costFirst: ["hold", "steel", "admin"], joint: ["hold", "steel", "admin", "interviews", "retention"] };
  /* the reading at each checkpoint: what the cues say, then what AnsimusAi suggests */
  var SAY = {
    hold: { 2: ["The people and the review are in place. Recording by line covers two of the three lines.", "Hold. No change is needed."], 6: ["Everything the move needs is in place, and cost is responding as simulated. Late orders have risen since overtime was held, which was the risk named when the move was chosen.", "Adjust. Release overtime for dated orders only, or bring the scheduling fix forward."], 13: ["Cost of revenue held for the quarter. Late orders came back down after the schedule change in week 8.", "Keep the weekly review. It is now the plant's routine."] },
    steel: { 2: ["One supplier has been met and the Finance Director's time is booked. The second supplier has not been approached, and the plan had both in the first fortnight.", "Adjust. Book the second meeting this week, or tell Finance that the gain starts later."], 6: ["What the move needs is in place. The metric has not followed yet. One quote is in at the simulated price and the second is two weeks overdue.", "Adjust. Move the start of the gain by a month in the forecast."], 13: ["The price cut was won at the simulated size. It reached invoices four weeks late, so part of the quarter's gain was missed.", "The full monthly gain runs from April. Carry the shortfall into the next forecast."] },
    admin: { 2: ["The department heads have agreed and exceptions are routed. The first report by line is due at the January close.", "Hold. No change is needed."], 6: ["Everything is in place and admin cost is flat, as simulated. One side effect has appeared in Operations, where the delayed scheduling role is slowing the overtime fix.", "Hold the freeze. Ask the Managing Director to release the scheduling role as an exception."], 13: ["Admin cost stayed flat as a share of revenue. One role was released as an exception.", "Keep the freeze until margin recovers."] },
    interviews: { 2: ["The team is freed and the first interviews are held. Early replies point at delivery dates, not at service.", "Hold. Chase the remaining accounts and keep the larger retention budget back."], 6: ["The interviews are done and the cause is clear. The fix is not agreed with Operations, so the move is only part in place. Delivery complaints are rising.", "Adjust. Take the finding to Arjun this week. The fix is his to commit to."], 13: ["The cause was found in three weeks. The fix and the survey feed came late, so sentiment has stopped falling and retention has not turned yet.", "Rerun the retention scenarios on the delivery cause before any larger spend."] },
    retention: { 2: ["Terms are set and the analyst is tracking the offer.", "Hold. No change is needed."], 6: ["Sales time has been found for 14 of the 30 accounts. The move is only part in place, and people are the limit.", "Adjust. Narrow the offer to the largest accounts, or move the end date."], 13: ["Orders rose on the accounts that took the offer. Too few were reached to move retention by the two points simulated.", "Extend the offer to the remaining accounts before judging it."] },
    task: { 2: ["The task is recorded as done.", "Nothing further."], 6: ["The task is recorded as done.", "Nothing further."], 13: ["The task is recorded as done.", "Nothing further."] }
  };
  /* share of the simulated gain that shows in the monthly figures, months one to three */
  var DELIV = { hold: [1, 0.95, 1], steel: [0, 0.1, 0.67], opsBoth: [0.6, 0.62, 0.82], admin: [1, 1, 1.04], costFirst: [0.72, 0.74, 0.88], interviews: [0.1, 0.25, 0.45], retention: [0.7, 0.5, 0.5], joint: [0.65, 0.62, 0.74] };
  var LEARN = {
    steel: "The missing second supplier meeting in week 2 was the first sign of the late start. That cue now carries more weight for supplier moves, and their simulated start is a month slower.",
    hold: "Holding overtime raised late orders within four weeks. That side effect is now simulated with the move, not only listed beside it.",
    admin: "The freeze delivered as simulated. Confidence for this move rises.",
    interviews: "The interviews found a delivery cause, not a service one. The retention scenarios are rerun on that cause.",
    retention: "Sales time limited how many accounts the offer reached. That component is now sized when the move is chosen.",
    task: "Done as committed."
  };
  /* points that reach the Managing Director, by exception */
  var MDX = {
    admin: { 6: "<b>The scheduling role.</b> Kavita's freeze is holding it back, and the cues in Operations show late orders rising. Releasing it is an exception only the Managing Director can sign." },
    interviews: { 6: "<b>A fix that crosses two functions.</b> Anita's interviews point at delivery dates. The fix sits with Arjun and is not agreed yet." }
  };
  var META = { finance: { m: "oi", fmt: rs, unit: "Operating income a month" }, ops: { m: "gm", fmt: pc, unit: "Gross margin" }, commercial: { m: "nrr", fmt: pc, unit: "Net revenue retention" } };
  var NAMEK = { "A forecast on the cost commitments": "costFirst", "A forecast on every commitment": "joint", "Freeze admin growth until margin recovers": "admin", "Hold the cost to make": "hold", "Reprice the steel supply": "steel", "Hold the cost to make and reprice the steel supply": "opsBoth", "Interview the detractors, then fix the cause": "interviews", "Interview the detractors before funding a retention offer": "interviews", "Retention offer to existing accounts": "retention" };
  var STL = { listen: "Listening", ok: "On track", watch: "On track, one side effect", drift: "Drifting", off: "Off track", done: "Delivered", part: "Delivered in part", miss: "Not delivered" };
  var STC = { listen: "listen", ok: "ok", watch: "watch", drift: "drift", off: "off", done: "ok", part: "drift", miss: "off" };
  var RANK = { listen: 0, ok: 1, done: 1, watch: 2, drift: 3, part: 3, off: 4, miss: 4 };
  function keyFor(d) { return (d && d.k && (CUES[d.k] || PARTS[d.k])) ? d.k : (d && NAMEK[d.action]) || "task"; }
  function partsOf(k) { return PARTS[k] || [k]; }
  function noteAt(c, T) { var best = -1, t = ""; for (var w in c[6]) { if (+w <= T && +w > best) { best = +w; t = c[6][w]; } } return t; }
  function cueState(c, T) {
    var met = c[0] == "metric";
    if (T == 0) return { st: "listen", lab: "Listening", note: "" };
    if (c[0] == "side") { var bad = c[7] && T >= c[7][0] && T <= c[7][1]; return { st: bad ? "against" : "clear", lab: bad ? "Seen" : "Clear", note: noteAt(c, T) }; }
    if (c[4] != null && c[4] <= T) return { st: c[4] > c[3] ? "seenlate" : "seen", lab: met ? (c[4] > c[3] ? "Showing, late" : "Showing") : (c[4] > c[3] ? "In place, late" : "In place"), note: noteAt(c, T) };
    if (c[3] <= T) return { st: "late", lab: met ? "Not yet" : "Late", note: noteAt(c, T) };
    return { st: "wait", lab: "Not due", note: noteAt(c, T) };
  }
  /* earned value for one move at week T: the components planned and in place, as a share of the move's weighted components.
     by gives the count in place for people, process and technology. met gives the metrics due and moving. */
  function evOf(p, T) {
    var plan = 0, earn = 0, tot = 0, by = { people: [0, 0], process: [0, 0], tech: [0, 0] }, met = [0, 0];
    CUES[p].forEach(function (c) {
      var on = c[4] != null && c[4] <= T;
      if (COMP[c[0]]) { tot += c[5]; by[c[0]][1]++; if (on) by[c[0]][0]++; if (c[3] <= T) plan += c[5]; if (on) earn += c[5]; }
      else if (c[0] == "metric" && c[3] <= T) { met[1]++; if (on) met[0]++; }
    });
    return { plan: plan / tot * 100, earn: earn / tot * 100, by: by, met: met };
  }
  function partRead(p, T, k) {
    var e = evOf(p, T), against = CUES[p].some(function (c) { return c[0] == "side" && c[7] && T >= c[7][0] && T <= c[7][1]; }), st, gap = "";
    if (T == 0) st = "listen";
    else if (T >= 13) { var f = (DELIV[k] || DELIV[p] || [1, 1, 1])[2]; st = f >= 0.95 ? "done" : f >= 0.4 ? "part" : "miss"; }
    else {
      var q = e.plan ? e.earn / e.plan : 1, m = e.met[1] ? e.met[0] / e.met[1] : 1;
      if (q < 0.5) { st = "off"; gap = "It is not being put in place."; }
      else if (q < 0.9) { st = "drift"; gap = "It is only part in place."; }
      else if (m < 1) { st = "drift"; gap = "It is in place. The metric has not followed yet."; }
      else st = against ? "watch" : "ok";
    }
    var s = SAY[p][T] || ["", ""];
    return { p: p, st: st, plan: e.plan, earn: e.earn, by: e.by, met: e.met, gap: gap, say: s[0], opt: s[1] };
  }
  /* the whole reading for one commitment */
  function reading(d, T) {
    var k = keyFor(d), ps = partsOf(k), R = ps.map(function (p) { return partRead(p, T, ps.length == 1 ? k : p); }), worst = R[0], plan = 0, earn = 0, cues = 0, src = {}, first = 99;
    var by = { people: [0, 0], process: [0, 0], tech: [0, 0] }, met = [0, 0];
    R.forEach(function (r) { if (RANK[r.st] > RANK[worst.st]) worst = r; plan += r.plan / R.length; earn += r.earn / R.length; for (var c in by) { by[c][0] += r.by[c][0]; by[c][1] += r.by[c][1]; } met[0] += r.met[0]; met[1] += r.met[1]; });
    ps.forEach(function (p) { CUES[p].forEach(function (c) { cues++; src[c[2]] = 1; if (c[0] != "side" && c[3] < first) first = c[3]; }); });
    var st = worst.st; if (T >= 13 && ps.length > 1) { var f = (DELIV[k] || [1, 1, 1])[2]; st = f >= 0.95 ? "done" : f >= 0.4 ? "part" : "miss"; }
    return { k: k, parts: R, st: st, worst: worst, plan: plan, earn: earn, by: by, met: met, cues: cues, src: Object.keys(src), first: first };
  }
  /* the reported result for month h, as a share of the simulated gain */
  function reported(B, k, h, m) { var b = run(B, {}, h)[m]; if (!LEVK(k)) return b; var s = run(B, LEVK(k), h)[m], f = (DELIV[k] || [1, 1, 1])[h - 1]; return b + f * (s - b); }
  function LEVK(k) { return k == "task" ? null : LEV[k]; }
  /* one chart, two bands on the same weeks: earned value on top, the owner's own metric underneath */
  function evChart(d, T) {
    var k = keyFor(d), ps = partsOf(k), M = META[d.chair], B = read(), hasRes = !!(M && LEVK(k));
    var W = 1150, Lp = 64, Rp = 186, t1 = 30, b1 = 150, t2 = 208, b2 = hasRes ? 352 : 150, Hh = hasRes ? 392 : 190;
    var X = function (w) { return Lp + w / 13 * (W - Lp - Rp); }, Y1 = function (v) { return b1 - v / 100 * (b1 - t1); }, s = "";
    function path(pts, Y) { return pts.map(function (p, i) { return (i ? "L" : "M") + X(p[0]).toFixed(1) + "," + Y(p[1]).toFixed(1); }).join(""); }
    function steps(idx, upto) { var ev = {}; ps.forEach(function (p) { var tot = 0; CUES[p].forEach(function (c) { if (COMP[c[0]]) tot += c[5]; }); CUES[p].forEach(function (c) { if (!COMP[c[0]] || c[idx] == null || c[idx] > upto) return; ev[c[idx]] = (ev[c[idx]] || 0) + c[5] / tot * 100 / ps.length; }); }); var pts = [[0, 0]], cum = 0; Object.keys(ev).map(Number).sort(function (a, b) { return a - b; }).forEach(function (w) { cum += ev[w]; pts.push([w, cum]); }); if (pts[pts.length - 1][0] < upto) pts.push([upto, cum]); return pts; }
    s += '<text x="' + Lp + '" y="16" class="bt">Earned value. The people, process and technology the move needs, put in place.</text>';
    [0, 50, 100].forEach(function (v) { s += '<line x1="' + Lp + '" x2="' + (W - Rp) + '" y1="' + Y1(v) + '" y2="' + Y1(v) + '" stroke="#E3E7EE"/><text x="' + (Lp - 8) + '" y="' + (Y1(v) + 4) + '" text-anchor="end">' + v + '%</text>'; });
    var pl = steps(3, 13), en = steps(4, T), eNow = en[en.length - 1][1], pNow = 0; pl.forEach(function (p) { if (p[0] <= T) pNow = p[1]; });
    s += '<path d="' + path(pl, Y1) + '" fill="none" stroke="' + GREY + '" stroke-width="2.2" stroke-dasharray="6 5" stroke-linejoin="round"/><text x="' + (X(13) + 8) + '" y="' + (Y1(100) + 4) + '">Planned 100%</text>';
    if (T > 0) { s += '<path d="' + path(en, Y1) + '" fill="none" stroke="' + NAVY + '" stroke-width="3" stroke-linejoin="round"/><circle cx="' + X(T) + '" cy="' + Y1(eNow) + '" r="5" fill="' + NAVY + '"/><text x="' + (X(T) + 9) + '" y="' + (Y1(eNow) + (T >= 13 ? 20 : 15)) + '" style="fill:' + NAVY + ';font-weight:700">In place ' + n0(eNow) + '%</text>'; }
    if (hasRes) {
      var key = { gm: "GrossMargin_pct", oi: "OperatingIncome_000s", nrr: "NRR_pct" }[M.m], wk = [0, 5, 9, 13], v0 = B.L[key];
      var base = [v0], sim = [v0], rep = [v0]; for (var h = 1; h <= 3; h++) { base.push(run(B, {}, h)[M.m]); sim.push(run(B, LEVK(k), h)[M.m]); rep.push(reported(B, k, h, M.m)); }
      var all = base.concat(sim, rep), mx = Math.max.apply(null, all), mn = Math.min.apply(null, all), pad = (mx - mn) * 0.18 || 1; mx += pad; mn -= pad;
      var Y2 = function (v) { return b2 - (v - mn) / (mx - mn) * (b2 - t2); };
      s += '<text x="' + Lp + '" y="' + (t2 - 14) + '" class="bt">The metric it should drive. ' + M.unit + ', from the month-end figures.</text>';
      [mn + pad, mx - pad].forEach(function (v) { s += '<line x1="' + Lp + '" x2="' + (W - Rp) + '" y1="' + Y2(v) + '" y2="' + Y2(v) + '" stroke="#E3E7EE"/><text x="' + (Lp - 8) + '" y="' + (Y2(v) + 4) + '" text-anchor="end">' + M.fmt(v) + '</text>'; });
      var zb = wk.map(function (w, i) { return [w, base[i]]; }), zs = wk.map(function (w, i) { return [w, sim[i]]; }), zr = zb.map(function (p, i) { return [p[0], rep[i]]; }).filter(function (p) { return p[0] <= T; });
      var ys = Y2(sim[3]), yb = Y2(base[3]); if (Math.abs(ys - yb) < 15) { var mid = (ys + yb) / 2, up = ys < yb ? -1 : 1; ys = mid + up * 8; yb = mid - up * 8; }
      s += '<path d="' + path(zb, Y2) + '" fill="none" stroke="' + ORANGE + '" stroke-width="2" stroke-dasharray="6 5"/><text x="' + (X(13) + 8) + '" y="' + (yb + 4) + '" style="fill:' + ORANGE + '">If nothing changes ' + M.fmt(base[3]) + '</text>';
      s += '<path d="' + path(zs, Y2) + '" fill="none" stroke="' + BLUE + '" stroke-width="2.2" stroke-dasharray="6 5"/><text x="' + (X(13) + 8) + '" y="' + (ys + 4) + '" style="fill:' + BLUE + '">As simulated ' + M.fmt(sim[3]) + '</text>';
      s += '<path d="' + path(zr, Y2) + '" fill="none" stroke="' + NAVY + '" stroke-width="3"/>';
      zr.forEach(function (p, i) { s += '<circle cx="' + X(p[0]) + '" cy="' + Y2(p[1]) + '" r="5" fill="' + NAVY + '"/>' + (i == zr.length - 1 && i > 0 ? '<text x="' + (X(p[0]) - 9) + '" y="' + (Y2(p[1]) + (p[1] <= sim[i] ? 20 : -11)) + '" text-anchor="end" style="fill:' + NAVY + ';font-weight:700">Reported ' + M.fmt(p[1]) + '</text>' : ''); });
    }
    s += '<line x1="' + X(T) + '" x2="' + X(T) + '" y1="' + (t1 - 6) + '" y2="' + b2 + '" stroke="#5B6577" stroke-dasharray="3 3"/>';
    WHEN.forEach(function (w, i) { s += '<text x="' + X(w) + '" y="' + (b2 + 22) + '" text-anchor="' + (i == 0 ? "start" : i == 3 ? "end" : "middle") + '"' + (w == T ? ' style="fill:' + NAVY + ';font-weight:700"' : '') + '>' + WLAB[i] + (w == T ? " · now" : "") + '</text>'; });
    for (var w2 = 1; w2 < 13; w2++) s += '<line x1="' + X(w2) + '" x2="' + X(w2) + '" y1="' + b2 + '" y2="' + (b2 + 5) + '" stroke="#C3CAD6"/>';
    return { svg: '<svg viewBox="0 0 ' + W + ' ' + Hh + '" width="100%" role="img" aria-label="Earned value from what has been put in place, and the metric it should drive, by week">' + s + '</svg>', plan: pNow, earn: T > 0 ? eNow : 0, hasRes: hasRes };
  }
  function line(o) {
    var W = o.w || 640, Hh = o.h || 240, Lp = 52, Rp = 16, T = 14, Bt = 26, n = o.labels.length;
    var all = []; o.series.forEach(function (s) { s.v.forEach(function (v) { if (v != null) all.push(v); }); });
    if (o.band) { all = all.concat(o.band.lo.filter(function (x) { return x != null; }), o.band.hi.filter(function (x) { return x != null; })); }
    if (o.ref) all.push(o.ref.y);
    var mx = Math.max.apply(null, all), mn = Math.min.apply(null, all), pad = (mx - mn) * 0.12 || 1; mx += pad; mn -= pad;
    var X = function (i) { return Lp + i / (n - 1) * (W - Lp - Rp); }, Y = function (v) { return Hh - Bt - (v - mn) / (mx - mn) * (Hh - Bt - T); };
    var s = "";
    for (var g = 0; g <= 3; g++) { var v = mn + (mx - mn) * g / 3; s += '<line x1="' + Lp + '" x2="' + (W - Rp) + '" y1="' + Y(v) + '" y2="' + Y(v) + '" stroke="#E3E7EE"/><text x="' + (Lp - 6) + '" y="' + (Y(v) + 4) + '" text-anchor="end">' + o.fmt(v) + '</text>'; }
    if (o.shade) s += '<rect x="' + X(o.shade[0]) + '" y="' + T + '" width="' + (X(o.shade[1]) - X(o.shade[0])) + '" height="' + (Hh - Bt - T) + '" fill="#FBF1E4"/>';
    if (o.split != null) s += '<line x1="' + X(o.split) + '" x2="' + X(o.split) + '" y1="' + T + '" y2="' + (Hh - Bt) + '" stroke="#5B6577" stroke-dasharray="3 3"/><text x="' + (X(o.split) - 5) + '" y="' + (T + 10) + '" text-anchor="end">actual</text><text x="' + (X(o.split) + 5) + '" y="' + (T + 10) + '">simulated</text>';
    if (o.ref) s += '<line x1="' + Lp + '" x2="' + (W - Rp) + '" y1="' + Y(o.ref.y) + '" y2="' + Y(o.ref.y) + '" stroke="#5B6577" stroke-dasharray="2 4"/><text x="' + (Lp + 4) + '" y="' + (Y(o.ref.y) - 5) + '">' + o.ref.label + '</text>';
    if (o.band) { var up = "", dn = ""; o.band.hi.forEach(function (v, i) { if (v != null) up += (up ? "L" : "M") + X(i) + "," + Y(v); }); for (var i = n - 1; i >= 0; i--) { if (o.band.lo[i] != null) dn += "L" + X(i) + "," + Y(o.band.lo[i]); } s += '<path d="' + up + dn + 'Z" fill="' + BLUE + '" opacity=".14"/>'; }
    o.series.forEach(function (q) {
      var d = ""; q.v.forEach(function (v, i) { if (v != null) d += (d && q.v[i - 1] != null ? "L" : "M") + X(i).toFixed(1) + "," + Y(v).toFixed(1); });
      s += '<path d="' + d + '" fill="none" stroke="' + q.c + '" stroke-width="' + (q.wd || 2.2) + '"' + (q.dash ? ' stroke-dasharray="6 5"' : '') + ' stroke-linejoin="round"/>';
      if (q.end) { var li = -1; q.v.forEach(function (v, i) { if (v != null) li = i; }); s += '<circle cx="' + X(li) + '" cy="' + Y(q.v[li]) + '" r="4" fill="' + q.c + '"/>'; }
      if (q.marks) q.marks.forEach(function (m) { s += '<circle cx="' + X(m.i) + '" cy="' + Y(q.v[m.i]) + '" r="5" fill="#fff" stroke="' + ORANGE + '" stroke-width="2"/><text x="' + X(m.i) + '" y="' + (Y(q.v[m.i]) - 10) + '" text-anchor="middle" style="fill:' + ORANGE + '">' + m.t + '</text>'; });
    });
    var ticks = o.ticks || [0, Math.floor((n - 1) / 2), n - 1];
    ticks.forEach(function (i) { s += '<text x="' + X(i) + '" y="' + (Hh - 7) + '" text-anchor="' + (i == 0 ? "start" : i == n - 1 ? "end" : "middle") + '">' + o.labels[i] + '</text>'; });
    return '<svg viewBox="0 0 ' + W + ' ' + Hh + '" width="100%" role="img" aria-label="' + esc(o.alt) + '">' + s + '</svg>';
  }
  function bridge(items, alt) {      /* items: [label, value, kind] kind = start | step | end */
    var W = 640, Hh = 250, T = 26, Bt = 34, n = items.length, bw = (W - 20) / n * 0.62, top = Math.max(items[0][1], items[n - 1][1]) * 1.12;
    var Y = function (v) { return Hh - Bt - v / top * (Hh - Bt - T); }, s = "", runv = 0;
    items.forEach(function (it, i) {
      var x = 10 + (i + 0.5) * (W - 20) / n - bw / 2, a, b, col;
      if (it[2] == "step") { a = runv; b = runv + it[1]; col = it[1] < 0 ? ORANGE : GREEN; runv = b; } else { a = 0; b = it[1]; col = NAVY; runv = it[1]; }
      var y = Y(Math.max(a, b)), h = Math.max(1.5, Math.abs(Y(a) - Y(b)));
      s += '<rect x="' + x + '" y="' + y + '" width="' + bw + '" height="' + h + '" fill="' + col + '" rx="2"/>';
      s += '<text x="' + (x + bw / 2) + '" y="' + (y - 6) + '" text-anchor="middle" style="fill:#1C2333;font-weight:700;font-size:12px">' + (it[2] == "step" ? sg(it[1], p1) + " pts" : pc(it[1])) + '</text>';
      s += '<text x="' + (x + bw / 2) + '" y="' + (Hh - 14) + '" text-anchor="middle">' + it[0] + '</text>';
      if (i < n - 1) s += '<line x1="' + (x + bw) + '" x2="' + (x + (W - 20) / n) + '" y1="' + Y(runv) + '" y2="' + Y(runv) + '" stroke="#9AA4B5" stroke-dasharray="2 3"/>';
    });
    return '<svg viewBox="0 0 ' + W + ' ' + Hh + '" width="100%" role="img" aria-label="' + esc(alt) + '">' + s + '</svg>';
  }
  function marginBridge(B) {
    var a = B.six, L = B.L, sh = function (r, k) { return r[k] / r.Revenue_000s * 100; };
    return bridge([[nice(a.Period), a.OpMargin_pct, "start"], ["Cost to make", -(sh(L, "CostOfRevenue_000s") - sh(a, "CostOfRevenue_000s")), "step"], ["Admin", -(sh(L, "GA_000s") - sh(a, "GA_000s")), "step"], ["Sales and marketing", -(sh(L, "SM_000s") - sh(a, "SM_000s")), "step"], ["R&D", -(sh(L, "RD_000s") - sh(a, "RD_000s")), "step"], [nice(L.Period), L.OpMargin_pct, "end"]], "Operating margin bridge by cost line");
  }
  function was(now, then, fmt, up) { var d = now - then; return { t: "was " + fmt(then) + " six months ago", st: Math.abs(d) < 1e-9 ? "ok" : ((d > 0) == !!up ? "ok" : "off") }; }
  var KPI = {
    finance: function (B) { var L = B.L, a = B.six, k = B.k, miss = B.r.filter(function (x) { return x.OCF_000s == null; }).length, o = was(L.OperatingIncome_000s, a.OperatingIncome_000s, rs, 1), m = was(L.OpMargin_pct, a.OpMargin_pct, pc, 1), g = was(B.ga[B.n], a.GA_000s / a.Revenue_000s * 100, pc, 0);
      return [["Operating income a month", rs(L.OperatingIncome_000s), o.t, o.st], ["Operating margin", pc(L.OpMargin_pct), m.t, m.st], ["Free cash flow a month", "about " + rs(L.OperatingIncome_000s * k), "at the latest cash conversion", "off"], ["Admin share of revenue", pc(B.ga[B.n]), g.t, g.st], ["Months with a cash figure", (B.r.length - miss) + " of " + B.r.length, miss ? "a gap to disclose" : "complete", miss ? "off" : "ok"]]; },
    ops: function (B) { var L = B.L, a = B.six, c0 = a.CostOfRevenue_000s / a.Revenue_000s * 100, g = was(L.GrossMargin_pct, a.GrossMargin_pct, pc, 1), c = was(B.cr[B.n], c0, pc, 0), e = was(L.RevPerEmployee, a.RevPerEmployee, function (v) { return "₹" + n0(v, 1) + "k"; }, 1);
      return [["Gross margin", pc(L.GrossMargin_pct), g.t, g.st], ["Cost of revenue share", pc(B.cr[B.n]), c.t, c.st], ["Margin lost a month", rs((B.cr[B.n] - c0) / 100 * L.Revenue_000s), "against the cost share six months ago", "off"], ["Revenue per employee", "₹" + n0(L.RevPerEmployee, 1) + "k", e.t, e.st], ["On-time delivery", "Not measured", "no source connected yet", "na"]]; },
    commercial: function (B) { var L = B.L, a = B.six, k = B.nps.length - 1, r = was(L.NRR_pct, a.NRR_pct, pc, 1), s2 = was(L.SM_pct_Rev, a.SM_pct_Rev, pc, 0);
      return [["Net revenue retention", pc(L.NRR_pct), r.t, r.st], ["Net Promoter Score", n0(B.nps[k]), "was " + n0(B.nps[k - 6]) + " six months ago.", "off"], ["Customers", n0(L.Customers), sg(L.Customers - a.Customers, n0) + " in six months", "ok"], ["Revenue growth a month", pc(B.g * 100), "average of the last three months", "ok"], ["Sales and marketing share", pc(L.SM_pct_Rev), s2.t + ". The cap is 10%.", L.SM_pct_Rev > 10 ? "off" : "ok"]]; }
  };
  function inbound(B, chair) {
    var base = run(B, {}), d = function (l) { return run(B, l).oi - base.oi; };
    if (chair == "finance") return [["Operations", "Hold the cost to make and reprice the steel supply", "Operating income " + sg(d(LEV.opsBoth), rs) + " a month by March."], ["Commercial", "Retention offer to existing accounts", "Operating income " + sg(d(LEV.retention), rs) + " a month while it runs. The return comes after March."], ["Commercial", "Interview the detractors, then fix the cause", "Operating income " + sg(d(LEV.interviews), rs) + " a month."]];
    if (chair == "ops") return [["Finance", "Freeze admin growth", "No effect on gross margin. A planned scheduling role is delayed."], ["Commercial", "Retention offer to existing accounts", "More repeat volume through the plant. Overtime pressure rises."], ["Commercial", "Interview the detractors, then fix the cause", "One fix will be asked of the plant once the cause is known."]];
    if (chair == "commercial") return [["Operations", "Hold the cost to make", "Less overtime risks late orders. That reaches Net Promoter Score."], ["Operations", "Move steel to a cheaper second source", "Lead time rises from 18 to 28 days. Operations is advised against it for that reason."], ["Finance", "Freeze admin growth", "No effect on customers. A second customer service role would have to wait."]];
    return [];
  }
  var WHY = {
    finance: function (B) { return { cal: ["The board meets in two weeks, and the pack needs a forecast.", "Board calendar"], data: "Operating income has fallen from " + rs(B.six.OperatingIncome_000s) + " to " + rs(B.L.OperatingIncome_000s) + " a month in six months." }; },
    ops: function (B) { return { cal: ["The two steel supply contracts come up for renewal in March.", "Contract register"], data: "Gross margin has fallen from " + pc(B.six.GrossMargin_pct) + " to " + pc(B.L.GrossMargin_pct) + " in six months. " + n0(B.prodShare) + "% of the fall in operating margin sits in the cost to make." }; },
    commercial: function (B) { return { cal: ["Next quarter's sales and marketing budget is set in two weeks.", "Budget calendar"], data: "Net revenue retention has slipped from " + pc(B.six.NRR_pct) + " to " + pc(B.L.NRR_pct) + " in six months, while the customer count rose by " + n0(B.L.Customers - B.six.Customers) + "." }; }
  };
export { H, NAVY, BLUE, ORANGE, GREY, GREEN, LEV, REQ, outbound, mix, n0, rs, pc, sg, p1, avg, sd, diffs, nice, mon, esc, hash, dataSig, dataStamp,
  read, run, band, across, three, CM, WT, WHEN, WLAB, FEED, TYPE, COMP, SRC, CUES, MOVE, PARTS, SAY, DELIV, LEARN, MDX, META, NAMEK, STL, STC, RANK,
  keyFor, partsOf, cueState, reading, reported, evChart, line, bridge, marginBridge, was, KPI, inbound, WHY };
