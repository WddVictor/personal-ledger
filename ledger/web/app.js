(() => {
  const root = document.getElementById("ledger-workbench");
  if (!root) return;

  const TYPES = {
    duplicate: {
      label: "疑似重复",
      short: "重复",
      icon: "copy",
      tone: "amber",
      confirm: "确认合并",
      reject: "不是同一笔",
      connector: "同一笔？",
      connectorIcon: "link-2",
    },
    transfer: {
      label: "内部搬运",
      short: "搬运",
      icon: "arrow-left-right",
      tone: "blue",
      confirm: "确认搬运",
      reject: "不是搬运",
      connector: "资金搬运",
      connectorIcon: "arrow-left-right",
    },
    refund: {
      label: "退款冲正",
      short: "退款",
      icon: "rotate-ccw",
      tone: "purple",
      confirm: "确认冲正",
      reject: "不是这笔",
      connector: "冲正",
      connectorIcon: "rotate-ccw",
    },
    category: {
      label: "分类建议",
      short: "分类",
      icon: "tags",
      tone: "green",
      confirm: "确认分类",
      reject: "不是这单",
      connector: "",
      connectorIcon: "tags",
    },
    funding: {
      label: "出资账户",
      short: "出资",
      icon: "credit-card",
      tone: "slate",
      confirm: "保存账户",
      reject: "",
      connector: "",
      connectorIcon: "credit-card",
    },
  };

  const SOURCES = {
    wechat: { label: "微信支付", mark: "微", cls: "wechat", account: "零钱" },
    alipay: { label: "支付宝", mark: "支", cls: "alipay", account: "余额" },
    cmb: { label: "招商银行", mark: "招", cls: "cmb", account: "储蓄卡" },
    adjustment: { label: "退款调整", mark: "调", cls: "adjustment", account: "系统生成" },
  };

  const FALLBACK_CATEGORIES = ["餐饮", "交通", "购物", "居住", "医疗", "其他"];
  const KIND_LABELS = {
    wechat_wallet: "零钱",
    alipay_balance: "余额",
    bank_card: "储蓄卡",
    credit_card: "信用卡",
    investment: "理财",
  };
  const EMPTY_COUNTS = {
    all: 0,
    duplicate: 0,
    transfer: 0,
    refund: 0,
    category: 0,
    funding: 0,
  };

  const state = {
    view: "review",
    month: null,
    months: [],
    filter: "all",
    selectedId: null,
    processed: 0,
    total: 0,
    counts: { ...EMPTY_COUNTS },
    summary: { income_cents: 0, expense_cents: 0, net_cents: 0 },
    categories: [],
    accounts: [],
    fundingRules: [],
    zeroTransactions: [],
    zeroCount: 0,
    report: null,
    features: [],
    hasTransactions: false,
    categoryChoice: "餐饮",
    fundingAccount: "",
    last: null,
    loading: true,
    error: "",
    busy: false,
    skipped: new Set(),
    importFiles: [],
    importRunning: false,
    rulePreview: null,
    ruleCanonical: {},
    ruleNames: {},
    rulesBusy: false,
  };

  let items = [];
  let loadSequence = 0;
  let toastTimer = null;

  const byId = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value).replace(/[&<>"']/g, (char) => {
      const map = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
      return map[char];
    });
  const money = (cents) =>
    (cents < 0 ? "-" : "") +
    "¥" +
    (Math.abs(cents) / 100).toLocaleString("zh-CN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  const monthLabel = (month) => {
    if (!month || month.length !== 7) return month || "当前月份";
    return `${month.slice(0, 4)}年${Number(month.slice(5, 7))}月`;
  };
  const formatBytes = (bytes) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };
  const zeroItems = () => items.filter((item) => item.zero === true);
  const filtered = () => {
    if (state.filter === "zero") return zeroItems();
    const base =
      state.filter === "all" ? items : items.filter((item) => item.type === state.filter);
    return base.filter((item) => item.zero !== true);
  };
  const currentItem = () => items.find((item) => item.id === state.selectedId) || null;

  const accountKey = (account) => {
    const key = account.key || {};
    if (!key.tail) return `no-tail|${key.kind || ""}|${key.institution || ""}|${account.id}`;
    return [key.kind || "", key.institution || "", key.tail || ""].join("|");
  };

  const accountGroups = () => {
    const groups = new Map();
    for (const account of state.accounts) {
      const key = accountKey(account);
      if (!groups.has(key)) {
        groups.set(key, {
          key,
          kind: account.kind,
          kindLabel: account.kind_label || KIND_LABELS[account.kind] || account.kind || "账户",
          institution: account.institution || "",
          tail: account.tail || "",
          accounts: [],
        });
      }
      groups.get(key).accounts.push(account);
    }
    return [...groups.values()]
      .map((group) => {
        group.accounts.sort(
          (left, right) =>
            (right.transaction_count || 0) - (left.transaction_count || 0) ||
            left.id - right.id,
        );
        group.transactionCount = group.accounts.reduce(
          (sum, account) => sum + (account.transaction_count || 0),
          0,
        );
        return group;
      })
      .sort(
        (left, right) =>
          (right.accounts.length > 1 ? 1 : 0) - (left.accounts.length > 1 ? 1 : 0) ||
          right.transactionCount - left.transactionCount ||
          left.key.localeCompare(right.key),
      );
  };

  const groupLabel = (group) =>
    [group.kindLabel, group.institution, group.tail ? `尾号 ${group.tail}` : ""]
      .filter(Boolean)
      .join(" · ");

  const ruleKeyLabel = (key) =>
    [KIND_LABELS[key.kind] || key.kind, key.institution, key.tail ? `尾号 ${key.tail}` : ""]
      .filter(Boolean)
      .join(" · ");

  const ensureSelection = () => {
    const list = filtered();
    if (!list.some((item) => item.id === state.selectedId)) {
      state.selectedId = list[0] ? list[0].id : null;
    }
  };

  const syncChoices = () => {
    const item = currentItem();
    if (item && item.type === "category") {
      state.categoryChoice =
        item.suggestion || state.categories[0] || FALLBACK_CATEGORIES[0] || "其他";
    }
    if (item && item.type === "funding") {
      const exists = state.accounts.some(
        (account) => String(account.id) === state.fundingAccount,
      );
      if (!exists) {
        state.fundingAccount = state.accounts[0] ? String(state.accounts[0].id) : "";
      }
    }
  };

  const selectItem = (id) => {
    state.selectedId = id;
    syncChoices();
    renderAll();
  };

  const renderTxn = (subject) => {
    const source = SOURCES[subject.platform] || SOURCES.adjustment;
    const directionClass = subject.unknown
      ? "neutral"
      : subject.direction === "in"
        ? "in"
        : subject.direction === "neutral"
          ? "neutral"
          : "out";
    const directionText =
      subject.dir_text ||
      (subject.direction === "in"
        ? subject.is_refund
          ? "退款"
          : "收入"
        : subject.direction === "neutral"
          ? "不计收支"
          : "支出");
    const amountText = subject.unknown
      ? "金额未知"
      : subject.direction === "in" && subject.is_refund
        ? "+" + money(subject.amount)
        : money(subject.amount);
    const accountLine = subject.tail
      ? subject.account + " · " + subject.tail
      : subject.account;
    return `
      <div class="txn">
        <div class="txn-top">
          <div class="source">
            <span class="source-mark ${source.cls}" aria-hidden="true">${source.mark}</span>
            <span class="source-copy">
              <strong>${esc(source.label)}</strong>
              <span>${esc(accountLine)}</span>
            </span>
          </div>
          <span class="dir ${directionClass}">${esc(directionText)}</span>
        </div>
        <div class="txn-amount ${directionClass}">${amountText}</div>
        <div class="txn-merchant">${esc(subject.merchant)}</div>
        <div class="txn-foot">
          <span>${esc(subject.time)}</span>
          <span>${esc(subject.desc)}</span>
        </div>
      </div>
    `;
  };

  const renderConnector = (item) => {
    const type = TYPES[item.type];
    return `
      <div class="connector" aria-hidden="true">
        <span class="connector-line"></span>
        <span class="connector-icon"><i data-lucide="${item.connector_icon || type.connectorIcon}" aria-hidden="true"></i></span>
        <span class="connector-label">${esc(item.connector || type.connector)}</span>
        <span class="connector-line"></span>
      </div>
    `;
  };

  const renderEvidence = (evidence) =>
    (evidence || [])
      .map((entry) => {
        const tone = entry.tone === "warn" ? " is-warn" : "";
        const icon = entry.tone === "warn" ? "circle-alert" : "check";
        return `<span class="chip${tone}"><i data-lucide="${icon}" aria-hidden="true"></i>${esc(entry.text)}</span>`;
      })
      .join("");

  const renderSideNote = (note) => {
    if (!note) return "";
    return `
      <div class="side-note">
        <span class="note-kicker">${esc(note.kicker)}</span>
        <strong>${esc(note.title)}</strong>
        <p>${esc(note.body)}</p>
        <span class="note-route"><i data-lucide="arrow-right" aria-hidden="true"></i>${esc(note.route)}</span>
      </div>
    `;
  };

  const renderSubjectArea = (item) => {
    const subjects = item.subjects || [];
    if (!subjects.length) return "";
    if (subjects.length === 1) {
      const note = renderSideNote(item.side_note);
      return `<div class="single-layout${note ? "" : " is-full"}">${renderTxn(subjects[0])}${note}</div>`;
    }
    const rest = subjects.slice(1);
    const right =
      rest.length === 1
        ? renderTxn(rest[0])
        : `<div class="txn-stack">${rest.map(renderTxn).join("")}</div>`;
    return `
      <div class="txn-grid">
        ${renderTxn(subjects[0])}
        ${renderConnector(item)}
        ${right}
      </div>
    `;
  };

  const renderTypeControls = (item) => {
    if (item.type === "category") {
      const categories = state.categories.length ? state.categories : FALLBACK_CATEGORIES;
      const suggestion = item.suggestion || categories[0] || "其他";
      const confidence =
        item.confidence > 0 ? ` · 置信度 ${Math.round(item.confidence * 100)}%` : "";
      return `
        <div class="pick-block">
          <div class="pick-head">
            <span>归到</span>
            <span class="pick-note">AI 建议：${esc(suggestion)}${confidence}</span>
          </div>
          <div class="cat-chips" role="group" aria-label="选择分类">
            ${categories
              .map(
                (category) => `
                  <button
                    type="button"
                    class="cat-chip"
                    data-cat="${esc(category)}"
                    aria-pressed="${state.categoryChoice === category ? "true" : "false"}"
                  >${esc(category)}</button>
                `,
              )
              .join("")}
          </div>
        </div>
      `;
    }

    if (item.type === "funding") {
      if (!state.accounts.length) {
        return `
          <div class="funding-block">
            <span class="field-label">出资账户</span>
            <p class="field-note">
              还没有可选账户；先在终端执行
              <span class="hint-code">ledger review assign-funding ${item.id} --kind bank_card --institution ... --tail ...</span>
            </p>
          </div>
        `;
      }
      const selected =
        state.fundingAccount || (state.accounts[0] ? String(state.accounts[0].id) : "");
      return `
        <div class="funding-block">
          <label class="field-label" for="funding-account">出资账户</label>
          <div class="funding-row">
            <select class="select" id="funding-account">
              ${state.accounts
                .map(
                  (account) =>
                    `<option value="${account.id}" ${String(account.id) === selected ? "selected" : ""}>${esc(account.label)}</option>`,
                )
                .join("")}
            </select>
            <span class="field-note">保存后用于跨来源去重</span>
          </div>
        </div>
      `;
    }

    return "";
  };

  const confidenceText = (confidence) =>
    confidence > 0 ? Math.round(confidence * 100) + "%" : "需人工";

  const loadingCard = () => `
    <section class="empty-card">
      <div class="empty-icon"><i data-lucide="clock" aria-hidden="true"></i></div>
      <h1>正在读取待确认项</h1>
      <p>从本地 SQLite 加载 ${esc(monthLabel(state.month))} 的对账队列。</p>
    </section>
  `;

  const errorCard = () => `
    <section class="empty-card is-error">
      <div class="empty-icon"><i data-lucide="circle-alert" aria-hidden="true"></i></div>
      <h1>读取失败</h1>
      <p>${esc(state.error)}</p>
      <button type="button" class="btn" data-action="reload">
        <i data-lucide="refresh-cw" aria-hidden="true"></i>重试
      </button>
    </section>
  `;

  const noTransactionsCard = () => `
    <section class="empty-card">
      <div class="empty-icon"><i data-lucide="file-text" aria-hidden="true"></i></div>
      <h1>还没有账单数据</h1>
      <p>拖入微信 / 支付宝 / 招行账单，导入后会自动匹配；也可以继续用命令行导入。</p>
      <div class="done-actions">
        <button type="button" class="btn btn-primary" data-action="open-import">
          <i data-lucide="upload" aria-hidden="true"></i>导入账单
        </button>
        <button type="button" class="btn" data-action="reload">
          <i data-lucide="refresh-cw" aria-hidden="true"></i>重新读取
        </button>
      </div>
      <code class="hint-code">ledger run &lt;目录&gt; --month ${esc(state.month || "YYYY-MM")}</code>
    </section>
  `;

  const doneCard = () => `
    <section class="done-card">
      <div class="done-ring"><i data-lucide="check-check" aria-hidden="true"></i></div>
      <h1>${state.total > 0 ? "本月对账完成" : "本月没有待确认项"}</h1>
      <p>${
        state.total > 0
          ? `已处理 ${state.processed} 项，月报数字现在是最终结果。`
          : "当前月份没有需要人工裁决的匹配。"
      }</p>
      <div class="done-metrics">
        <div><span>本月支出</span><strong>${money(state.summary.expense_cents)}</strong></div>
        <div><span>本月收入</span><strong>${money(state.summary.income_cents)}</strong></div>
        <div><span>净结余</span><strong>${money(state.summary.net_cents)}</strong></div>
      </div>
      <div class="done-actions">
        <button type="button" class="btn btn-primary" data-action="go-report">
          <i data-lucide="file-text" aria-hidden="true"></i>查看月报
        </button>
        <button type="button" class="btn" data-action="reload">
          <i data-lucide="refresh-cw" aria-hidden="true"></i>刷新
        </button>
      </div>
    </section>
  `;

  const filterEmptyCard = () => {
    const hiddenZero = state.filter !== "zero" ? zeroItems().length : 0;
    if (hiddenZero) {
      return `
        <section class="empty-card">
          <div class="empty-icon"><i data-lucide="check" aria-hidden="true"></i></div>
          <h1>只剩 0 元待确认项</h1>
          <p>队列默认隐藏 ${hiddenZero} 项 0 元交易，避免把优惠、红包或 0 元占位当成真实支出。需要核对时再打开它们。</p>
          <div class="done-actions">
            <button type="button" class="btn btn-primary" data-action="show-zero">查看 0 元</button>
            <button type="button" class="btn" data-action="show-all">看全部</button>
          </div>
        </section>
      `;
    }
    return `
      <section class="empty-card">
        <div class="empty-icon"><i data-lucide="check" aria-hidden="true"></i></div>
        <h1>这个筛选下处理完了</h1>
        <p>还有 ${items.length} 项在其他类型里。切回全部继续处理。</p>
        <button type="button" class="btn" data-action="show-all">看全部</button>
      </section>
    `;
  };

  const renderCard = () => {
    const wrap = byId("card-wrap");
    if (state.loading) {
      wrap.innerHTML = loadingCard();
      return;
    }
    if (state.error) {
      wrap.innerHTML = errorCard();
      return;
    }
    if (!state.hasTransactions) {
      wrap.innerHTML = noTransactionsCard();
      return;
    }
    if (!items.length) {
      wrap.innerHTML = doneCard();
      return;
    }

    const list = filtered();
    const item = currentItem();
    if (!item) {
      wrap.innerHTML = filterEmptyCard();
      return;
    }

    const type = TYPES[item.type];
    const index = list.findIndex((entry) => entry.id === item.id);
    const position = index >= 0 ? index + 1 : 1;
    const total = list.length || 1;
    const noFundingAccounts = item.type === "funding" && !state.accounts.length;
    const confirmLabel =
      item.type === "category"
        ? `确认分类 · ${state.categoryChoice}`
        : item.type === "funding"
          ? "保存账户"
          : type.confirm;
    const kbdHint =
      item.type === "funding"
        ? "<kbd>Y</kbd> 保存 <kbd>S</kbd> 稍后"
        : "<kbd>Y</kbd> 确认 <kbd>N</kbd> 不是 <kbd>S</kbd> 稍后";
    const rejectButton =
      item.type === "funding"
        ? ""
        : `<button type="button" class="btn" data-action="reject"><i data-lucide="x" aria-hidden="true"></i>${esc(type.reject)}</button>`;

    wrap.innerHTML = `
      <article class="review-card" aria-labelledby="card-title">
        <div class="card-head">
          <div class="card-title-row">
            <span class="type-badge tone-${type.tone}">
              <i data-lucide="${type.icon}" aria-hidden="true"></i>${esc(type.label)} · #${item.id}
            </span>
            <h1 class="card-title" id="card-title">${esc(item.title)}</h1>
          </div>
          <div class="card-meta">
            <span class="confidence">
              <span class="conf-meter"><i style="width: ${Math.round(item.confidence * 100)}%"></i></span>
              ${confidenceText(item.confidence)}
            </span>
            <span class="position">第 ${position} / ${total} 项</span>
          </div>
        </div>
        <div class="card-body">
          ${renderSubjectArea(item)}
          <div>
            <span class="block-label">依据</span>
            <div class="evidence-row">${renderEvidence(item.evidence)}</div>
          </div>
          <div class="verdict">
            <span class="verdict-icon"><i data-lucide="info" aria-hidden="true"></i></span>
            <div>
              <strong>这样处理</strong>
              <p>${esc(item.verdict)}</p>
            </div>
          </div>
          ${renderTypeControls(item)}
        </div>
        <div class="card-actions">
          <button type="button" class="btn btn-primary" data-action="confirm" ${noFundingAccounts ? "disabled" : ""}>
            <i data-lucide="check" aria-hidden="true"></i>${esc(confirmLabel)}
          </button>
          ${rejectButton}
          <button type="button" class="btn btn-ghost" data-action="skip">
            <i data-lucide="clock" aria-hidden="true"></i>稍后
          </button>
          <span class="kbd-hint">${kbdHint}</span>
        </div>
      </article>
    `;
  };

  const renderFilters = () => {
    const el = byId("filters");
    const order = ["all", "duplicate", "transfer", "refund", "category", "funding"];
    const zeroPending = zeroItems().length;
    const visibleCount = (key) =>
      items.filter(
        (item) => item.zero !== true && (key === "all" || item.type === key),
      ).length;
    el.innerHTML =
      order
      .map((key) => {
        const label = key === "all" ? "全部" : TYPES[key].short;
        const active = state.filter === key ? " is-active" : "";
        return `
          <button type="button" class="filter${active}" data-filter="${key}">
            ${label} <b>${visibleCount(key)}</b>
          </button>
        `;
      })
      .join("") +
      `
        <button
          type="button"
          class="filter filter-zero${state.filter === "zero" ? " is-active" : ""}"
          data-filter="zero"
          title="显示被默认隐藏的 0 元交易"
        >
          0 元 <b>${zeroPending}</b>
        </button>
      `;
  };

  const renderQueue = () => {
    const el = byId("queue");
    const hint = byId("queue-hint");
    const list = filtered();
    if (state.loading) {
      hint.textContent = "正在读取";
      el.innerHTML = `<div class="queue-empty">正在读取…</div>`;
      return;
    }
    if (state.error) {
      hint.textContent = "读取失败";
      el.innerHTML = `<div class="queue-empty">读取失败</div>`;
      return;
    }
    const hiddenZero = state.filter !== "zero" ? zeroItems().length : 0;
    const filterLabel =
      state.filter === "zero" ? "0 元" : state.filter === "all" ? "全部" : TYPES[state.filter].short;
    hint.textContent = `${filterLabel} ${list.length} 项${hiddenZero ? ` · 隐藏 0 元 ${hiddenZero}` : ""}`;
    if (!list.length) {
      el.innerHTML = `<div class="queue-empty">这个筛选下没有待确认项</div>`;
      return;
    }
    el.innerHTML = list
      .map((item) => {
        const type = TYPES[item.type];
        const active = item.id === state.selectedId ? " is-active" : "";
        const first = item.subjects && item.subjects[0];
        const day = first && first.time ? first.time.slice(0, 5) : "";
        return `
          <button
            type="button"
            class="queue-item${active}"
            data-id="${item.id}"
            aria-pressed="${item.id === state.selectedId ? "true" : "false"}"
            aria-label="${esc(type.label)} #${item.id}，${esc(item.summary_merchant)}，${money(item.summary_amount_cents)}"
          >
            <span class="q-rail tone-${type.tone}" aria-hidden="true"></span>
            <span class="q-copy">
              <span class="q-title">${esc(type.short)} <span class="q-id">#${item.id}</span></span>
              <span class="q-sub">${esc(day)} · ${esc(item.summary_merchant)}</span>
            </span>
            <span class="q-amount">${money(item.summary_amount_cents)}</span>
          </button>
        `;
      })
      .join("");
  };

  const renderRecent = () => {
    const el = byId("recent");
    if (!state.last) {
      el.innerHTML = `
        <span class="recent-label">最近处理</span>
        <span class="recent-item" style="color: var(--muted)">还没有处理记录；拿不准的按 S 稍后。</span>
        <span class="recent-spacer"></span>
        <span class="recent-hint">按时间顺序 · 处理完自动跳下一条</span>
      `;
      return;
    }
    const meta = TYPES[state.last.item.type];
    const verb =
      state.last.action === "confirm"
        ? "已确认"
        : state.last.action === "reject"
          ? "已排除"
          : "已稍后";
    el.innerHTML = `
      <span class="recent-label">最近处理</span>
      <span class="recent-item"><span class="status-dot"></span>${verb} #${state.last.item.id} ${esc(meta.short)}</span>
      <span class="recent-spacer"></span>
      <span class="recent-hint">按时间顺序 · 处理完自动跳下一条</span>
    `;
  };

  const renderProgress = () => {
    const income = byId("metric-income");
    const expense = byId("metric-expense");
    const net = byId("metric-net");
    const pending = byId("metric-pending");
    const copy = byId("progress-copy-text");
    const pctLabel = byId("progress-pct");
    const fill = byId("progress-fill");
    const bar = byId("progressbar");

    if (state.loading) {
      income.textContent = "—";
      expense.textContent = "—";
      net.textContent = "—";
      pending.textContent = "—";
      byId("pending-count").textContent = "—";
      copy.textContent = "正在读取…";
      pctLabel.textContent = "—";
      fill.style.width = "0%";
      bar.setAttribute("aria-valuenow", "0");
      return;
    }
    if (state.error) {
      income.textContent = "—";
      expense.textContent = "—";
      net.textContent = "—";
      pending.textContent = "—";
      byId("pending-count").textContent = "—";
      copy.textContent = "读取失败";
      pctLabel.textContent = "—";
      fill.style.width = "0%";
      bar.setAttribute("aria-valuenow", "0");
      return;
    }

    const hasData = state.hasTransactions;
    income.textContent = hasData ? money(state.summary.income_cents) : "—";
    expense.textContent = hasData ? money(state.summary.expense_cents) : "—";
    net.textContent = hasData ? money(state.summary.net_cents) : "—";
    pending.textContent = items.length;
    byId("pending-count").textContent = items.length;
    const hiddenZero = zeroItems().length;
    const pendingHint = hiddenZero
      ? `其中 ${hiddenZero} 项为 0 元，默认不在队列显示`
      : "";
    pending.title = pendingHint;
    byId("pending-count").title = pendingHint;

    const pct = state.total
      ? Math.round((state.processed / state.total) * 100)
      : hasData
        ? 100
        : 0;
    copy.innerHTML = state.total
      ? `已处理 <strong>${state.processed}</strong> / ${state.total}`
      : hasData
        ? "暂无待确认"
        : "没有账单数据";
    pctLabel.textContent = hasData ? pct + "%" : "—";
    fill.style.width = pct + "%";
    bar.setAttribute("aria-valuenow", String(pct));
  };

  const renderMonthSelect = () => {
    const select = byId("month-select");
    const months = state.months.length
      ? state.months.slice()
      : state.month
        ? [state.month]
        : [];
    if (state.month && !months.includes(state.month)) months.unshift(state.month);
    if (!months.length) {
      select.innerHTML = `<option value="">读取中…</option>`;
      select.disabled = true;
      return;
    }
    select.innerHTML = months
      .map((month) => `<option value="${esc(month)}">${esc(monthLabel(month))}</option>`)
      .join("");
    select.value = state.month || months[0];
    select.disabled = state.loading;
  };

  const categoryRowsHtml = (rows, emptyText) => {
    if (!rows || !rows.length) {
      return `<p class="report-empty">${esc(emptyText)}</p>`;
    }
    const max = Math.max(...rows.map((row) => Math.abs(row.cents)), 1);
    return rows
      .map(
        (row) => `
          <div class="cat-row">
            <span class="cat-name">${esc(row.name)}</span>
            <span class="bar-track"><span class="bar-fill" style="width: ${(Math.abs(row.cents) / max) * 100}%"></span></span>
            <span class="cat-amount">${money(row.cents)}</span>
            <span class="cat-pct">${(Math.abs(row.pct || 0) * 100).toFixed(1)}%</span>
          </div>
        `,
      )
      .join("");
  };

  const merchantRowsHtml = (rows) => {
    if (!rows || !rows.length) {
      return `<li><span class="merchant-rank">—</span><span>本月暂无支出</span><span class="merchant-amount">¥0.00</span></li>`;
    }
    return rows
      .map(
        (row, index) => `
          <li>
            <span class="merchant-rank">${index + 1}</span>
            <span>${esc(row.name)}</span>
            <span class="merchant-amount">${money(row.cents)}</span>
          </li>
        `,
      )
      .join("");
  };

  const warningRowsHtml = (warnings) => {
    if (!warnings || !warnings.length) {
      return `<li class="is-ok"><i data-lucide="check" aria-hidden="true"></i><span>无告警</span></li>`;
    }
    return warnings
      .map(
        (warning) => `
          <li>
            <i data-lucide="circle-alert" aria-hidden="true"></i>
            <span>${esc(warning)}</span>
          </li>
        `,
      )
      .join("");
  };

  const renderReport = () => {
    const el = byId("report-view");
    if (!el) return;
    if (state.loading) {
      el.innerHTML = `
        <section class="empty-card">
          <div class="empty-icon"><i data-lucide="clock" aria-hidden="true"></i></div>
          <h1>正在生成月报</h1>
          <p>从本地 SQLite 汇总 ${esc(monthLabel(state.month))} 的账本。</p>
        </section>
      `;
      return;
    }
    if (state.error) {
      el.innerHTML = `
        <section class="empty-card is-error">
          <div class="empty-icon"><i data-lucide="circle-alert" aria-hidden="true"></i></div>
          <h1>读取失败</h1>
          <p>${esc(state.error)}</p>
          <button type="button" class="btn" data-action="reload">重试</button>
        </section>
      `;
      return;
    }
    if (!state.hasTransactions) {
      el.innerHTML = `
        <section class="empty-card">
          <div class="empty-icon"><i data-lucide="file-text" aria-hidden="true"></i></div>
          <h1>还没有账单数据</h1>
          <p>导入账单后，这里会生成月报。</p>
          <button type="button" class="btn btn-primary" data-action="open-import">
            <i data-lucide="upload" aria-hidden="true"></i>导入账单
          </button>
        </section>
      `;
      return;
    }
    if (!state.report) {
      const oldService = !state.features.includes("report");
      el.innerHTML = oldService
        ? `
          <section class="empty-card is-error">
            <div class="empty-icon"><i data-lucide="refresh-cw" aria-hidden="true"></i></div>
            <h1>后台服务是旧版本</h1>
            <p>当前服务没有月报接口。先打开“停止个人账本.app”，再重新打开“个人账本.app”。</p>
            <button type="button" class="btn" data-action="reload">重新读取</button>
          </section>
        `
        : `
          <section class="empty-card">
            <div class="empty-icon"><i data-lucide="file-text" aria-hidden="true"></i></div>
            <h1>月报暂不可用</h1>
            <p>本月没有可展示的汇总数据。</p>
            <button type="button" class="btn" data-action="reload">重新读取</button>
          </section>
        `;
      return;
    }

    const report = state.report;
    const summary = report.summary || {};
    const warnings = report.warnings || [];
    const pending = summary.review_count || 0;
    const strip = pending
      ? `
        <div class="report-warning">
          <span class="warn-icon"><i data-lucide="circle-alert" aria-hidden="true"></i></span>
          <span>还有 <strong>${pending}</strong> 项待确认，月报数字可能变化。</span>
          <button type="button" class="btn btn-sm" data-view-tab="review">去处理</button>
        </div>
      `
      : warnings.length
        ? `
          <div class="report-warning">
            <span class="warn-icon"><i data-lucide="circle-alert" aria-hidden="true"></i></span>
            <span>有 ${warnings.length} 条数据质量告警，详见下方。</span>
          </div>
        `
        : `
          <div class="report-warning is-ok">
            <span class="warn-icon"><i data-lucide="check" aria-hidden="true"></i></span>
            <span>本月对账已完成，月报数字为最终结果。</span>
          </div>
        `;

    el.innerHTML = `
      ${strip}
      <section class="report-hero">
        <div>
          <p class="eyebrow">${esc(monthLabel(report.month || state.month))} · 月报</p>
          <h1>本月支出 <span>${money(summary.expense_cents || 0)}</span></h1>
          <p class="report-sub">
            收入 ${money(summary.income_cents || 0)} ·
            净结余 ${money(summary.net_cents || 0)} ·
            退款冲正 ${money(summary.refund_cents || 0)}
          </p>
        </div>
        <div class="report-side">
          <div>
            <span>内部搬运</span>
            <strong>${money(summary.transfer_cents || 0)}</strong>
            <small>不计收支</small>
          </div>
          <div>
            <span>计入统计</span>
            <strong>${summary.transaction_count || 0} 笔</strong>
            <small>${pending ? "含未确认" : "已对账"}</small>
          </div>
        </div>
      </section>
      <div class="report-grid">
        <section class="panel">
          <div class="panel-head"><h2>支出分类</h2><span>占支出</span></div>
          <div class="cat-list">${categoryRowsHtml(report.expense_categories, "本月暂无支出")}</div>
        </section>
        <section class="panel">
          <div class="panel-head"><h2>支出最高商户</h2><span>本月</span></div>
          <ol class="merchant-list">${merchantRowsHtml(report.top_merchants)}</ol>
        </section>
      </div>
      <div class="report-grid">
        <section class="panel">
          <div class="panel-head"><h2>收入分类</h2><span>${money(summary.income_cents || 0)}</span></div>
          <div class="cat-list">${categoryRowsHtml(report.income_categories, "本月暂无收入")}</div>
        </section>
        <section class="panel">
          <div class="panel-head"><h2>数据质量</h2><span>${warnings.length ? `${warnings.length} 条告警` : "无告警"}</span></div>
          <ul class="quality-list">${warningRowsHtml(warnings)}</ul>
        </section>
      </div>
    `;
  };

  const zeroRowsHtml = () => {
    const rows = state.zeroTransactions || [];
    if (!rows.length) {
      return `<p class="rules-empty">本月没有 0 元交易。</p>`;
    }
    return `
      <div class="zero-table">
        <div class="zero-row is-head" aria-hidden="true">
          <span>日期</span>
          <span>来源</span>
          <span>商户</span>
          <span>出资账户</span>
          <span>状态</span>
        </div>
        ${rows
          .map(
            (row) => `
              <div class="zero-row">
                <span class="zero-date">${esc(row.date || "")}</span>
                <span class="zero-platform">${esc(row.platform || "")}</span>
                <span class="zero-merchant" title="${esc(row.source_file || "")}">
                  <strong>${esc(row.merchant || "未知商户")}</strong>
                  <small>${esc(row.source_file || row.description || "—")}</small>
                </span>
                <span class="zero-funding">${esc(row.funding_account || "未识别")}</span>
                <span>
                  <span class="zero-badge${row.in_review ? " is-open" : ""}">
                    ${row.in_review ? "待确认" : "已处理"}
                  </span>
                </span>
              </div>
            `,
          )
          .join("")}
      </div>
    `;
  };

  const ruleKeyFromSource = (key) =>
    [key.kind || "", key.institution || "", key.tail || ""].join("|");

  const accountGroupHtml = (group, existingRuleKeys) => {
    const hasRule = existingRuleKeys.has(group.key);
    const canonical =
      group.accounts.find(
        (account) => String(account.id) === String(state.ruleCanonical[group.key]),
      ) || group.accounts[0];
    const canonicalLabel = canonical ? canonical.label : groupLabel(group);
    const defaultName = `归并到 ${canonicalLabel}`;
    const ruleName = state.ruleNames[group.key] || defaultName;
    const previewState =
      state.rulePreview && state.rulePreview.key === group.key ? state.rulePreview : null;
    const preview = previewState ? previewState.preview : null;
    const variantRows = group.accounts
      .map(
        (account) => `
          <label class="account-variant">
            <input
              type="radio"
              name="canonical-${esc(group.key)}"
              value="${account.id}"
              data-rule-canonical="${esc(group.key)}"
              ${account.id === canonical.id ? "checked" : ""}
              ${hasRule ? "disabled" : ""}
            >
            <span class="variant-copy">
              <strong>${esc(account.label)}</strong>
              <span>${account.transaction_count || 0} 笔 · ${money(account.total_cents || 0)}</span>
            </span>
            <span class="variant-role">${account.id === canonical.id ? "主账户" : ""}</span>
          </label>
        `,
      )
      .join("");

    return `
      <div class="account-group${hasRule ? " has-rule" : ""}">
        <div class="account-group-head">
          <div>
            <strong>${esc(groupLabel(group))}</strong>
            <span>${group.accounts.length} 个账户变体 · ${group.transactionCount} 笔</span>
          </div>
          ${hasRule ? `<span class="rule-badge">已有规则</span>` : ""}
        </div>
        <div class="account-variants">${variantRows}</div>
        ${
          hasRule
            ? `<p class="group-note">同一机构、同一尾号的新变体会在下次导入后自动归并到主账户。</p>`
            : `
              <div class="rule-builder">
                <input
                  class="text-input"
                  type="text"
                  data-rule-name="${esc(group.key)}"
                  value="${esc(ruleName)}"
                  aria-label="归并规则名称"
                  placeholder="规则名称"
                >
                <button
                  type="button"
                  class="btn btn-sm"
                  data-rule-preview="${esc(group.key)}"
                  ${state.rulesBusy ? "disabled" : ""}
                >
                  <i data-lucide="help-circle" aria-hidden="true"></i>预览
                </button>
              </div>
              ${
                preview
                  ? `
                    <div class="rule-preview">
                      <div class="rule-preview-head">
                        <i data-lucide="info" aria-hidden="true"></i>
                        <strong>预览归并结果</strong>
                      </div>
                      <p>
                        保留 <strong>${esc(preview.canonical.label)}</strong>，将移动
                        <strong>${preview.moved_transaction_count} 笔</strong>
                        （${money(preview.moved_total_cents || 0)}）到主账户。
                      </p>
                      <p class="rule-preview-detail">
                        涉及变体：${
                          preview.moved_accounts && preview.moved_accounts.length
                            ? preview.moved_accounts.map((account) => esc(account.label)).join("、")
                            : "当前没有待移动交易，规则会用于以后导入的同尾号变体"
                        }
                      </p>
                      <div class="rule-preview-actions">
                        <button
                          type="button"
                          class="btn btn-primary btn-sm"
                          data-rule-create="${esc(group.key)}"
                          ${state.rulesBusy ? "disabled" : ""}
                        >
                          <i data-lucide="plus" aria-hidden="true"></i>创建规则
                        </button>
                        <button type="button" class="btn btn-sm" data-rule-cancel>
                          取消
                        </button>
                      </div>
                    </div>
                  `
                  : ""
              }
            `
        }
      </div>
    `;
  };

  const fundingRuleRowsHtml = () => {
    const rules = state.fundingRules || [];
    if (!rules.length) {
      return `<p class="rules-empty">还没有归并规则。创建后，导入账单时会自动把同机构、同尾号的账户变体归到主账户。</p>`;
    }
    return rules
      .map(
        (rule) => `
          <div class="funding-rule">
            <div class="funding-rule-copy">
              <strong>${esc(rule.name)}</strong>
              <span>保留 ${esc(rule.canonical_label)} · ${rule.source_key_count} 组尾号</span>
              <div class="rule-key-list">
                ${(rule.source_keys || [])
                  .map((key) => `<span class="rule-key">${esc(ruleKeyLabel(key))}</span>`)
                  .join("")}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-sm rule-delete"
              data-rule-delete="${rule.id}"
              ${state.rulesBusy ? "disabled" : ""}
            >
              <i data-lucide="x" aria-hidden="true"></i>删除
            </button>
          </div>
        `,
      )
      .join("");
  };

  const renderRules = () => {
    const el = byId("rules-view");
    if (!el) return;
    if (state.loading) {
      el.innerHTML = `
        <section class="empty-card">
          <div class="empty-icon"><i data-lucide="clock" aria-hidden="true"></i></div>
          <h1>正在读取规则</h1>
          <p>从本地 SQLite 加载 0 元交易和出资账户。</p>
        </section>
      `;
      return;
    }
    if (state.error) {
      el.innerHTML = `
        <section class="empty-card is-error">
          <div class="empty-icon"><i data-lucide="circle-alert" aria-hidden="true"></i></div>
          <h1>读取失败</h1>
          <p>${esc(state.error)}</p>
          <button type="button" class="btn" data-action="reload">重试</button>
        </section>
      `;
      return;
    }
    if (!state.hasTransactions) {
      el.innerHTML = `
        <section class="empty-card">
          <div class="empty-icon"><i data-lucide="file-text" aria-hidden="true"></i></div>
          <h1>还没有账单数据</h1>
          <p>导入账单后，这里会显示 0 元交易和可归并的出资账户。</p>
          <button type="button" class="btn btn-primary" data-action="open-import">
            <i data-lucide="upload" aria-hidden="true"></i>导入账单
          </button>
        </section>
      `;
      return;
    }

    const groups = accountGroups();
    const mergeGroups = groups.filter((group) => group.accounts.length > 1);
    const singleCount = groups.length - mergeGroups.length;
    const existingRuleKeys = new Set(
      (state.fundingRules || []).flatMap((rule) =>
        (rule.source_keys || []).map(ruleKeyFromSource),
      ),
    );
    const zeroPending = zeroItems().length;

    el.innerHTML = `
      <section class="rules-overview">
        <div>
          <span>0 元交易</span>
          <strong>${state.zeroCount || state.zeroTransactions.length}</strong>
          <small>默认不进队列，也不计入月报</small>
        </div>
        <div>
          <span>可归并账户组</span>
          <strong>${mergeGroups.length}</strong>
          <small>同类型 + 同机构 + 同尾号</small>
        </div>
        <div>
          <span>已有规则</span>
          <strong>${(state.fundingRules || []).length}</strong>
          <small>每次匹配前自动应用</small>
        </div>
      </section>

      <section class="panel rules-panel">
        <div class="panel-head">
          <div>
            <h2>0 元交易</h2>
            <p>全部列出，方便核对过滤是否误伤真实交易。</p>
          </div>
          <div class="panel-head-actions">
            ${
              zeroPending
                ? `<button type="button" class="btn btn-sm" data-action="show-zero">队列里有 ${zeroPending} 项待确认</button>`
                : `<span>${state.zeroTransactions.length} 笔</span>`
            }
          </div>
        </div>
        ${zeroRowsHtml()}
      </section>

      <div class="rules-grid">
        <section class="panel rules-panel">
          <div class="panel-head">
            <div>
              <h2>出资账户归并</h2>
              <p>同一机构、同一尾号的不同后缀视为同一张卡。</p>
            </div>
            <span>${mergeGroups.length} 组可归并</span>
          </div>
          <div class="account-groups">
            ${
              mergeGroups.length
                ? mergeGroups
                    .map((group) => accountGroupHtml(group, existingRuleKeys))
                    .join("")
                : `<p class="rules-empty">没有发现同尾号的多账户变体。${singleCount ? `另有 ${singleCount} 个单账户无需归并。` : ""}</p>`
            }
          </div>
        </section>

        <section class="panel rules-panel">
          <div class="panel-head">
            <div>
              <h2>已创建的规则</h2>
              <p>删除只停止后续归并，不会回滚已移动的交易。</p>
            </div>
            <span>${(state.fundingRules || []).length} 条</span>
          </div>
          <div class="funding-rules">${fundingRuleRowsHtml()}</div>
        </section>
      </div>
    `;
    refreshIcons();
  };

  const refreshIcons = () => {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons({ attrs: { width: 16, height: 16 } });
    }
  };

  const renderAll = () => {
    renderProgress();
    renderFilters();
    renderQueue();
    renderCard();
    renderRecent();
    renderMonthSelect();
    renderReport();
    renderRules();
    refreshIcons();
  };

  const showToast = (text, isError = false) => {
    const toast = byId("toast");
    const icon = toast.querySelector(".toast-icon");
    icon.innerHTML = `<i data-lucide="${isError ? "circle-alert" : "check"}" aria-hidden="true"></i>`;
    toast.classList.toggle("is-error", Boolean(isError));
    byId("toast-text").textContent = text;
    toast.hidden = false;
    refreshIcons();
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, 7000);
  };

  const openConfig = async () => {
    try {
      const response = await fetch("/api/open-config", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Ledger-UI": "1",
        },
        body: "{}",
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      showToast("已打开 config.toml");
    } catch (error) {
      let message = error instanceof Error ? error.message : "打开失败";
      if (/not found|404/i.test(message)) {
        message = "后台服务是旧版本，请重新打开个人账本.app";
      }
      showToast(`打开配置失败：${message}`, true);
    }
  };

  const applyPayload = (data, preferredId = null) => {
    const monthChanged = state.month !== data.month;
    state.month = data.month;
    state.months = data.months || [];
    state.hasTransactions = Boolean(data.has_transactions);
    state.processed = data.processed || 0;
    state.total = data.total || 0;
    state.counts = data.counts || { ...EMPTY_COUNTS };
    state.summary = data.summary || { income_cents: 0, expense_cents: 0, net_cents: 0 };
    state.categories = data.categories || [];
    state.accounts = data.accounts || [];
    state.fundingRules = data.funding_rules || [];
    state.zeroTransactions = data.zero_transactions || [];
    state.zeroCount = data.zero_count ?? state.zeroTransactions.length;
    state.report = data.report || null;
    state.features = data.features || [];
    state.error = "";
    state.loading = false;
    if (monthChanged) {
      state.rulePreview = null;
      state.ruleCanonical = {};
      state.ruleNames = {};
    }

    const incoming = (data.items || []).slice();
    if (state.skipped.size) {
      items = incoming
        .filter((item) => !state.skipped.has(item.id))
        .concat(incoming.filter((item) => state.skipped.has(item.id)));
    } else {
      items = incoming;
    }

    const candidate = preferredId != null ? preferredId : state.selectedId;
    if (items.some((item) => item.id === candidate)) {
      state.selectedId = candidate;
    } else {
      state.selectedId = items[0] ? items[0].id : null;
    }
    ensureSelection();
    syncChoices();
  };

  const load = async (month = null, options = {}) => {
    const sequence = ++loadSequence;
    state.loading = true;
    state.error = "";
    if (month) state.month = month;
    renderAll();
    try {
      const query = state.month ? `?month=${encodeURIComponent(state.month)}` : "";
      const response = await fetch(`/api/review${query}`, { cache: "no-store" });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (sequence !== loadSequence) return;
      applyPayload(data, options.preferredId ?? null);
      renderAll();
    } catch (error) {
      if (sequence !== loadSequence) return;
      state.loading = false;
      state.error = error instanceof Error ? error.message : "读取失败";
      renderAll();
    }
  };

  const postAction = async (item, action, body = {}) => {
    const response = await fetch(`/api/review/${item.id}/${action}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Ledger-UI": "1",
      },
      body: JSON.stringify({ month: state.month, ...body }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      throw new Error(data.error || `HTTP ${response.status}`);
    }
    return data.payload;
  };

  const appendImportNotice = (message) => {
    const box = byId("import-results");
    const row = document.createElement("div");
    row.className = "import-result is-failed";
    row.innerHTML = `
      <div class="import-result-head">
        <i data-lucide="circle-alert" aria-hidden="true"></i>
        <strong>${esc(message)}</strong>
      </div>
    `;
    box.appendChild(row);
    refreshIcons();
  };

  const updateImportControls = () => {
    const start = byId("start-import");
    if (!start) return;
    start.disabled = state.importRunning || !state.importFiles.length;
    start.innerHTML = state.importRunning
      ? '<i data-lucide="clock" aria-hidden="true"></i>导入中…'
      : '<i data-lucide="upload" aria-hidden="true"></i>开始导入';
    root.querySelectorAll("[data-close-import]").forEach((button) => {
      button.disabled = state.importRunning;
    });
    root.querySelectorAll("[data-remove-import]").forEach((button) => {
      button.disabled = state.importRunning;
    });
    const mismatch = byId("allow-mismatch");
    if (mismatch) mismatch.disabled = state.importRunning;
    refreshIcons();
  };

  const renderImportFiles = () => {
    const list = byId("import-file-list");
    if (!list) return;
    list.innerHTML = state.importFiles
      .map(
        (file, index) => `
          <div class="import-file">
            <span class="import-file-name">${esc(file.name)}</span>
            <span class="import-file-size">${formatBytes(file.size)}</span>
            <button
              type="button"
              class="import-file-remove"
              data-remove-import="${index}"
              aria-label="移除 ${esc(file.name)}"
            >
              <i data-lucide="x" aria-hidden="true"></i>
            </button>
          </div>
        `,
      )
      .join("");
    updateImportControls();
  };

  const openImport = () => {
    state.importFiles = [];
    state.importRunning = false;
    byId("import-results").innerHTML = "";
    byId("allow-mismatch").checked = false;
    renderImportFiles();
    const dialog = byId("import-dialog");
    if (!dialog) return;
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    refreshIcons();
  };

  const closeImport = () => {
    if (state.importRunning) return;
    const dialog = byId("import-dialog");
    if (!dialog) return;
    if (typeof dialog.close === "function" && dialog.open) dialog.close();
    else dialog.removeAttribute("open");
  };

  const addImportFiles = (files) => {
    if (state.importRunning) return;
    const allowed = /\.(xlsx|csv|pdf)$/i;
    const max = 40 * 1024 * 1024;
    const valid = [];
    for (const file of Array.from(files || [])) {
      if (!allowed.test(file.name)) {
        appendImportNotice(`${file.name}：只支持 .xlsx / .csv / .pdf`);
        continue;
      }
      if (file.size > max) {
        appendImportNotice(`${file.name}：超过 40MB`);
        continue;
      }
      valid.push(file);
    }
    if (valid.length) {
      state.importFiles.push(...valid);
      renderImportFiles();
    }
  };

  const importStatusText = (info, ok) => {
    if (!ok) return "导入失败";
    if (info.status === "skipped") return "已导入过 · 跳过";
    if (info.status === "imported") {
      return `已导入 · 解析 ${info.parsed_count} 笔 · 新增 ${info.new_transactions} 笔`;
    }
    return info.status || "完成";
  };

  const renderImportResult = (row, file, data) => {
    const info = data.import || {};
    const ok = Boolean(data.ok);
    const warnings = (info.warnings || [])
      .map((warning) => `<li>${esc(warning)}</li>`)
      .join("");
    row.className = `import-result${ok ? "" : " is-failed"}`;
    row.innerHTML = `
      <div class="import-result-head">
        <i data-lucide="${ok ? "check" : "circle-alert"}" aria-hidden="true"></i>
        <strong>${esc(file.name)}</strong>
        <span class="import-result-status">${esc(importStatusText(info, ok))}</span>
      </div>
      ${warnings ? `<ul class="import-warnings">${warnings}</ul>` : ""}
    `;
    refreshIcons();
  };

  const renderImportFailure = (row, file, message) => {
    row.className = "import-result is-failed";
    row.innerHTML = `
      <div class="import-result-head">
        <i data-lucide="circle-alert" aria-hidden="true"></i>
        <strong>${esc(file.name)}</strong>
        <span class="import-result-status">${esc(message)}</span>
      </div>
    `;
    refreshIcons();
  };

  const startImport = async () => {
    if (state.importRunning || !state.importFiles.length) return;
    state.importRunning = true;
    updateImportControls();
    byId("import-results").innerHTML = "";
    let lastPayload = null;
    let okCount = 0;
    let failCount = 0;

    for (const file of state.importFiles) {
      const row = document.createElement("div");
      row.className = "import-result";
      row.innerHTML = `
        <div class="import-result-head">
          <i data-lucide="clock" aria-hidden="true"></i>
          <strong>${esc(file.name)}</strong>
          <span class="import-result-status">导入中…</span>
        </div>
      `;
      byId("import-results").appendChild(row);
      refreshIcons();
      try {
        const response = await fetch("/api/import", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Ledger-UI": "1",
            "X-Ledger-Filename": encodeURIComponent(file.name),
            "X-Ledger-Allow-Mismatch": byId("allow-mismatch").checked ? "1" : "0",
          },
          body: file,
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
        renderImportResult(row, file, data);
        if (data.payload) lastPayload = data.payload;
        if (data.ok) okCount += 1;
        else failCount += 1;
      } catch (error) {
        let message = error instanceof Error ? error.message : "请求失败";
        if (/not found|404/i.test(message)) {
          message = "后台服务是旧版本，请先停止并重新打开个人账本.app";
        }
        renderImportFailure(row, file, message);
        failCount += 1;
      }
    }

    if (lastPayload) {
      applyPayload(lastPayload);
      renderAll();
    }
    state.importRunning = false;
    updateImportControls();

    const summary = document.createElement("div");
    summary.className = `import-result${failCount ? " is-failed" : ""}`;
    summary.innerHTML = `
      <div class="import-result-head">
        <i data-lucide="${failCount ? "circle-alert" : "check"}" aria-hidden="true"></i>
        <strong>导入完成</strong>
        <span class="import-result-status">${okCount} 成功${failCount ? ` · ${failCount} 失败` : ""}</span>
      </div>
    `;
    byId("import-results").prepend(summary);
    refreshIcons();

    if (okCount > 0 && failCount === 0) {
      closeImport();
      switchView("report");
      showToast("导入完成，月报已生成");
    }
  };

  const confirmText = (item) => {
    if (item.type === "duplicate") return `已确认 #${item.id} · 本月支出只计一次`;
    if (item.type === "transfer") return `已确认 #${item.id} · 标记为内部搬运`;
    if (item.type === "refund") return `已确认 #${item.id} · 已冲减原消费`;
    if (item.type === "category") return `已确认 #${item.id} · 归到「${state.categoryChoice}」`;
    const account = state.accounts.find(
      (entry) => String(entry.id) === state.fundingAccount,
    );
    return `已保存 #${item.id} · ${account ? account.label : "出资账户"}`;
  };

  const resolveCurrent = async (action) => {
    const item = currentItem();
    if (!item || state.busy || state.loading || state.error) return;

    if (action === "skip") {
      const listBefore = filtered();
      const position = listBefore.findIndex((entry) => entry.id === item.id);
      const next = listBefore
        .slice(position + 1)
        .concat(listBefore.slice(0, position))
        .find((entry) => entry.id !== item.id);
      items = items.filter((entry) => entry.id !== item.id);
      items.push(item);
      state.skipped.add(item.id);
      state.last = { item, action };
      state.selectedId = next ? next.id : item.id;
      syncChoices();
      renderAll();
      showToast(`已稍后 #${item.id} · ${TYPES[item.type].short}`);
      return;
    }

    state.busy = true;
    const listBefore = filtered();
    const position = listBefore.findIndex((entry) => entry.id === item.id);
    const next =
      listBefore[position + 1] ||
      listBefore[position - 1] ||
      null;
    try {
      let payload;
      if (action === "confirm") {
        if (item.type === "funding") {
          if (!state.fundingAccount) {
            showToast("先选择一个出资账户", true);
            return;
          }
          payload = await postAction(item, "funding", {
            account_id: Number(state.fundingAccount),
          });
        } else if (item.type === "category") {
          payload = await postAction(item, "confirm", {
            category: state.categoryChoice,
          });
        } else {
          payload = await postAction(item, "confirm");
        }
      } else {
        payload = await postAction(item, "reject");
      }
      const message =
        action === "confirm"
          ? confirmText(item)
          : `已排除 #${item.id} · ${TYPES[item.type].short}`;
      state.skipped.delete(item.id);
      state.last = { item, action };
      applyPayload(payload, next ? next.id : null);
      renderAll();
      showToast(message);
    } catch (error) {
      const message = error instanceof Error ? error.message : "处理失败";
      showToast(`处理失败：${message}`, true);
      await load(state.month, { preferredId: item.id });
    } finally {
      state.busy = false;
    }
  };

  const fundingRuleInput = (group) => {
    const canonical =
      group.accounts.find(
        (account) => String(account.id) === String(state.ruleCanonical[group.key]),
      ) || group.accounts[0];
    return {
      source_account_ids: group.accounts.map((account) => Number(account.id)),
      canonical_account_id: Number(canonical.id),
      canonical_label: canonical.label,
    };
  };

  const previewFundingRule = async (key) => {
    if (state.rulesBusy) return;
    const group = accountGroups().find((entry) => entry.key === key);
    if (!group) return;
    state.rulesBusy = true;
    renderRules();
    try {
      const input = fundingRuleInput(group);
      const response = await fetch("/api/funding-rules/preview", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Ledger-UI": "1",
        },
        body: JSON.stringify({
          source_account_ids: input.source_account_ids,
          canonical_account_id: input.canonical_account_id,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.rulePreview = { key, preview: data.preview };
    } catch (error) {
      const message = error instanceof Error ? error.message : "预览失败";
      showToast(`预览失败：${message}`, true);
    } finally {
      state.rulesBusy = false;
      renderRules();
    }
  };

  const createFundingRule = async (key) => {
    if (state.rulesBusy) return;
    const group = accountGroups().find((entry) => entry.key === key);
    const previewState =
      state.rulePreview && state.rulePreview.key === key ? state.rulePreview : null;
    if (!group || !previewState) return;
    const input = fundingRuleInput(group);
    state.rulesBusy = true;
    renderRules();
    try {
      const response = await fetch("/api/funding-rules", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Ledger-UI": "1",
        },
        body: JSON.stringify({
          name: state.ruleNames[key] || `归并到 ${input.canonical_label}`,
          source_account_ids: input.source_account_ids,
          canonical_account_id: input.canonical_account_id,
          month: state.month,
        }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      applyPayload(data.payload);
      state.rulePreview = null;
      renderAll();
      showToast(`已创建归并规则 · ${groupLabel(group)}`);
    } catch (error) {
      const message = error instanceof Error ? error.message : "创建失败";
      showToast(`创建规则失败：${message}`, true);
    } finally {
      state.rulesBusy = false;
      renderRules();
    }
  };

  const deleteFundingRule = async (ruleId) => {
    if (state.rulesBusy) return;
    const rule = (state.fundingRules || []).find((entry) => entry.id === ruleId);
    if (!window.confirm(`删除规则「${rule ? rule.name : ruleId}」？\n已移动的交易不会回滚。`)) {
      return;
    }
    state.rulesBusy = true;
    renderRules();
    try {
      const response = await fetch(`/api/funding-rules/${ruleId}/delete`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Ledger-UI": "1",
        },
        body: JSON.stringify({ month: state.month }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.ok) throw new Error(data.error || `HTTP ${response.status}`);
      applyPayload(data.payload);
      state.rulePreview = null;
      renderAll();
      showToast("已删除归并规则；历史归并不变");
    } catch (error) {
      const message = error instanceof Error ? error.message : "删除失败";
      showToast(`删除规则失败：${message}`, true);
    } finally {
      state.rulesBusy = false;
      renderRules();
    }
  };

  const switchView = (view) => {
    state.view = view;
    const isReview = view === "review";
    const isReport = view === "report";
    const isRules = view === "rules";
    byId("panel-review").hidden = !isReview;
    byId("panel-report").hidden = !isReport;
    byId("panel-rules").hidden = !isRules;
    [["review", isReview], ["report", isReport], ["rules", isRules]].forEach(
      ([name, active]) => {
        const tab = byId(`tab-${name}`);
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", String(active));
      },
    );
    renderReport();
    renderRules();
    refreshIcons();
  };

  root.addEventListener("click", (event) => {
    if (event.target.closest("#open-config")) {
      openConfig();
      return;
    }

    if (event.target.closest("#open-import")) {
      openImport();
      return;
    }

    if (event.target.closest("[data-close-import]")) {
      closeImport();
      return;
    }

    const removeImport = event.target.closest("[data-remove-import]");
    if (removeImport) {
      const index = Number(removeImport.dataset.removeImport);
      state.importFiles.splice(index, 1);
      renderImportFiles();
      return;
    }

    if (event.target.closest("#start-import")) {
      startImport();
      return;
    }

    const tab = event.target.closest("[data-view-tab]");
    if (tab) {
      switchView(tab.dataset.viewTab);
      return;
    }

    const rulePreview = event.target.closest("[data-rule-preview]");
    if (rulePreview) {
      previewFundingRule(rulePreview.dataset.rulePreview);
      return;
    }

    const ruleCreate = event.target.closest("[data-rule-create]");
    if (ruleCreate) {
      createFundingRule(ruleCreate.dataset.ruleCreate);
      return;
    }

    if (event.target.closest("[data-rule-cancel]")) {
      state.rulePreview = null;
      renderRules();
      return;
    }

    const ruleDelete = event.target.closest("[data-rule-delete]");
    if (ruleDelete) {
      deleteFundingRule(Number(ruleDelete.dataset.ruleDelete));
      return;
    }

    const filterButton = event.target.closest("[data-filter]");
    if (filterButton) {
      state.filter = filterButton.dataset.filter;
      ensureSelection();
      syncChoices();
      renderAll();
      return;
    }

    const queueItem = event.target.closest(".queue-item");
    if (queueItem) {
      selectItem(Number(queueItem.dataset.id));
      return;
    }

    const category = event.target.closest("[data-cat]");
    if (category) {
      state.categoryChoice = category.dataset.cat;
      renderCard();
      refreshIcons();
      return;
    }

    const action = event.target.closest("[data-action]");
    if (!action || action.disabled) return;
    if (action.dataset.action === "confirm") {
      resolveCurrent("confirm");
    } else if (action.dataset.action === "reject") {
      resolveCurrent("reject");
    } else if (action.dataset.action === "skip") {
      resolveCurrent("skip");
    } else if (action.dataset.action === "open-import") {
      openImport();
    } else if (action.dataset.action === "reload") {
      load(state.month);
    } else if (action.dataset.action === "show-all") {
      state.filter = "all";
      ensureSelection();
      syncChoices();
      renderAll();
    } else if (action.dataset.action === "show-zero") {
      state.filter = "zero";
      switchView("review");
      ensureSelection();
      syncChoices();
      renderAll();
    } else if (action.dataset.action === "go-report") {
      switchView("report");
    } else if (action.dataset.action === "go-review") {
      switchView("review");
    }
  });

  root.addEventListener("input", (event) => {
    const nameInput = event.target.closest("[data-rule-name]");
    if (nameInput) {
      state.ruleNames[nameInput.dataset.ruleName] = nameInput.value;
    }
  });

  root.addEventListener("change", (event) => {
    if (event.target && event.target.id === "funding-account") {
      state.fundingAccount = event.target.value;
      renderCard();
      refreshIcons();
      return;
    }
    const canonical = event.target.closest("[data-rule-canonical]");
    if (canonical) {
      state.ruleCanonical[canonical.dataset.ruleCanonical] = Number(canonical.value);
      state.rulePreview = null;
      renderRules();
    }
  });

  byId("month-select").addEventListener("change", (event) => {
    const value = event.target.value;
    if (!value) return;
    byId("toast").hidden = true;
    state.month = value;
    state.filter = "all";
    state.selectedId = null;
    state.last = null;
    state.skipped.clear();
    state.busy = false;
    load(value);
  });

  const importDialog = byId("import-dialog");
  if (importDialog) {
    importDialog.addEventListener("cancel", (event) => {
      if (state.importRunning) event.preventDefault();
    });
    importDialog.addEventListener("click", (event) => {
      if (event.target === importDialog && !state.importRunning) closeImport();
    });
  }

  const importDrop = byId("import-drop");
  const importInput = byId("import-files");
  if (importDrop && importInput) {
    importInput.addEventListener("click", (event) => event.stopPropagation());
    importDrop.addEventListener("click", (event) => {
      if (event.target === importInput) return;
      if (!state.importRunning) importInput.click();
    });
    importDrop.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        if (!state.importRunning) importInput.click();
      }
    });
    importDrop.addEventListener("dragover", (event) => {
      event.preventDefault();
      importDrop.classList.add("is-dragover");
    });
    importDrop.addEventListener("dragleave", () => {
      importDrop.classList.remove("is-dragover");
    });
    importDrop.addEventListener("drop", (event) => {
      event.preventDefault();
      importDrop.classList.remove("is-dragover");
      addImportFiles(event.dataTransfer.files);
    });
    importInput.addEventListener("change", (event) => {
      addImportFiles(event.target.files);
      event.target.value = "";
    });
  }

  document.addEventListener("keydown", (event) => {
    if (state.view !== "review") return;
    const dialog = byId("import-dialog");
    if (dialog && dialog.open) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    const tag = (event.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    const item = currentItem();
    if (!item) return;
    const key = event.key.toLowerCase();
    if (key === "y") {
      event.preventDefault();
      resolveCurrent("confirm");
    } else if (key === "n" && item.type !== "funding") {
      event.preventDefault();
      resolveCurrent("reject");
    } else if (key === "s") {
      event.preventDefault();
      resolveCurrent("skip");
    }
  });

  renderAll();
  switchView("review");
  load(null);
})();
