/* 两种人工加急共用分工；查询、接手不记录取件/开工/计件。 */
(function (root) {
  "use strict";
  const BASE = "/api/purchase-warehouse/urgency";
  const esc = (v) =>
    String(v ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  const time = (v) => (v ? String(v).replace("T", " ").slice(0, 16) : "未记录");
  const status = (a) =>
    !a?.assignee_id ? "待安排" : a.accepted_at ? "已接手" : "待接手";
  const notification = {
    not_assigned: "暂未安排负责人，本次不群发。",
    self: "由本人跟进，可在这里确认接手。",
    queued: "站内通知已保存，飞书等待后台发送。",
    sending: "站内通知已保存，飞书发送结果待确认。",
    sent: "站内通知已保存，飞书已发送。",
    unbound: "站内通知已保存；负责人未绑定飞书，请另行联系本人。",
    failed: "分工已保存；飞书通知失败，请另行联系本人。",
    unknown: "分工已保存；飞书发送结果未知，请核对后联系本人。",
    unavailable: "分工已保存；负责人已停用或无质检权限，请重新安排。",
    obsolete: "这次通知已失效，请以当前分工为准。",
  };
  let dialog,
    state = null,
    options = {},
    serial = 0;
  const uuid = () =>
    crypto.randomUUID
      ? crypto.randomUUID()
      : (() => {
          const a = crypto.getRandomValues(new Uint8Array(16));
          a[6] = (a[6] & 15) | 64;
          a[8] = (a[8] & 63) | 128;
          const h = [...a].map((v) => v.toString(16).padStart(2, "0")).join("");
          return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
        })();
  async function api(path, method = "GET", body) {
    const abort = new AbortController(),
      timer = setTimeout(() => abort.abort(), 20000);
    try {
      const r = await fetch(path.startsWith("/api/") ? path : BASE + path, {
        method,
        credentials: "include",
        signal: abort.signal,
        ...(body === undefined
          ? {}
          : {
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(body),
            }),
      });
      let d;
      try {
        d = await r.json();
      } catch (_) {
        throw new Error("未收到完整回执，请先核对结果");
      }
      if (!r.ok) {
        const e = new Error(
          typeof d?.detail === "string"
            ? d.detail
            : r.status === 401
              ? "登录已过期，请登录后回到本页"
              : r.status === 403
                ? "当前账号没有办理权限"
                : "读取或保存失败（" + r.status + "）",
        );
        e.status = r.status;
        throw e;
      }
      return d;
    } finally {
      clearTimeout(timer);
    }
  }
  function create() {
    if (dialog) return;
    dialog = document.createElement("dialog");
    dialog.className = "urgency-work";
    dialog.setAttribute("aria-label", "加急分工与进度");
    document.body.append(dialog);
    dialog.addEventListener("cancel", (e) => {
      if (state?.busy) e.preventDefault();
    });
  }
  function msg(text, error = false) {
    const n = dialog.querySelector("[data-notice]");
    n.textContent = text;
    n.className = "uw-notice" + (error ? " uw-error" : "");
    n.hidden = !text;
  }
  function bind(selector, fn) {
    const n = dialog.querySelector(selector);
    if (n) n.onclick = fn;
  }
  function shell(title) {
    dialog.innerHTML = `<header class="uw-head"><h2>${esc(title)}</h2><button type="button" data-close>返回</button></header><p data-notice role="status" hidden></p><div data-body></div><div data-pending class="uw-actions" hidden><button type="button" data-check>核对上次结果</button><button type="button" data-retry hidden>按原内容重试</button></div>`;
    bind("[data-close]", () => {
      if (!state.busy) dialog.close();
    });
    bind("[data-check]", check);
    bind("[data-retry]", () => send(null, true));
  }
  function key() {
    return "warehouse-urgency:user:" + state.userId + ":pending";
  }
  function restore(userId) {
    state.userId = userId;
    try {
      state.pending = JSON.parse(sessionStorage.getItem(key()) || "null");
      state.storageFailed = false;
    } catch (_) {
      state.storageFailed = true;
      msg("无法读取本账号保留的操作，请恢复浏览器存储后重试。", true);
    }
  }
  function remember(value) {
    try {
      if (value) sessionStorage.setItem(key(), JSON.stringify(value));
      else sessionStorage.removeItem(key());
      state.pending = value;
      state.storageFailed = false;
      return true;
    } catch (_) {
      state.storageFailed = true;
      msg("浏览器无法保留本次请求，请保持本页，恢复存储后重试。", true);
      return false;
    }
  }
  function locks() {
    const locked =
      state.busy || !!state.pending || state.storageFailed || state.readFailed;
    dialog
      .querySelectorAll("[data-write],input,select,textarea")
      .forEach((n) => (n.disabled = locked));
    dialog.querySelector("[data-pending]").hidden = !state.pending;
    dialog.querySelector("[data-retry]").hidden = !state.retryable;
    dialog
      .querySelectorAll("[data-check],[data-retry],[data-refresh],[data-close]")
      .forEach((n) => (n.disabled = state.busy));
    if (state.pending && dialog.querySelector("[data-notice]").hidden)
      msg(
        state.busy
          ? "正在处理，请稍候…"
          : "上次保存结果还未核对，原内容已保留。先核对结果，再进行下一次操作。",
      );
  }
  async function begin(mode, extra = {}) {
    if (state?.busy) return false;
    create();
    state = {
      mode,
      ...extra,
      busy: false,
      pending: null,
      retryable: false,
      readFailed: false,
      storageFailed: false,
      userId: null,
      token: ++serial,
    };
    shell(
      mode === "mark"
        ? "标记本箱加急"
        : mode === "list"
          ? "我的加急"
          : "加急跟进",
    );
    if (!dialog.open) dialog.showModal();
    return true;
  }
  function historyHtml(data) {
    return (
      `<details><summary>安排、接手与转交记录${data.history_truncated ? "（最近30条）" : ""}</summary>` +
      (data.history || [])
        .map(
          (e) =>
            `<div class="uw-history"><b>${esc(e.actor_name)}</b> · ${esc(time(e.at))}<div>${e.action === "accept" ? "本人接手" : e.action === "created" ? "设置加急" : e.before?.assignee_name ? "转交" : "安排负责人"}${e.before?.assignee_name && e.action === "assign" ? "：" + esc(e.before.assignee_name) + " → " : e.action === "accept" ? "" : "："}${e.action === "accept" ? "" : esc(e.after?.assignee_name || "待安排")}</div></div>`,
        )
        .join("") +
      "</details>"
    );
  }
  function paintDetail(data) {
    const { source: s, assignment: a } = data;
    dialog.querySelector(".uw-head h2").textContent = "加急跟进";
    dialog.querySelector("[data-body]").innerHTML =
      `<h3>${esc(s.label)} · ${esc(s.scope)}</h3><p>${esc(s.reason || "未填写加急原因")}</p><p class="uw-muted">${esc(s.marked_by_name || "原设置人未记录")} 设置 · ${esc(time(s.marked_at))}</p><h3>${esc(a.assignee_name || "负责人待安排")} · ${status(a)}</h3><p>${s.active ? "这条加急仍在跟进。" : "这条加急已取消或结束，保留记录供查询。"}</p>${a.accepted_at ? "<p>接手时间：" + esc(time(a.accepted_at)) + "</p>" : ""}<p class="uw-muted">${esc(notification[a.notification_state] || (!a.assignee_id ? "这条旧加急尚未安排负责人。" : "通知结果未记录。"))}</p><div class="uw-actions">${data.can_accept ? '<button type="button" class="uw-primary" data-write data-accept>确认接手</button>' : ""}${data.can_assign ? '<button type="button" data-write data-transfer>' + (a.assignee_id ? "转交其他人" : "安排负责人") + "</button>" : ""}<button type="button" data-refresh>刷新当前分工</button></div><div data-picker hidden></div><p class="uw-muted">接手表示负责跟进。取件、开始质检仍按原入口记录实际操作人。</p>${historyHtml(data)}`;
    bind("[data-accept]", () =>
      send({
        path: `/work/${s.kind}/${s.id}`,
        body: { request_id: uuid(), version: a.version, action: "accept" },
      }),
    );
    const facts = document.createElement("p");
    facts.className = "uw-muted";
    facts.textContent = s.package_status
      ? "原箱状态：" +
        s.package_status +
        "；具体货品、配套和开工进度请查询原货。"
      : "本条分工不判断到货或配套情况，请查询原货核对。";
    const lookup = document.createElement("a");
    lookup.href =
      "/#/warehouse-qc/workbench?lookup=" + encodeURIComponent(s.label);
    lookup.target = "_top";
    lookup.textContent = "查询原货与作业进度";
    const actions = dialog.querySelector(".uw-actions");
    actions.before(facts);
    actions.append(lookup);
    bind("[data-transfer]", () => picker(false));
    bind("[data-refresh]", loadDetail);
    const progress = document.createElement("section");
    progress.setAttribute("data-progress", "");
    progress.innerHTML =
      '<h3>本批进度与通知</h3><p data-progress-status role="status">正在读取…</p><div data-progress-rows></div>';
    dialog.querySelector("[data-body]").append(progress);
    loadProgress(0);
    locks();
  }
  const progressStates = {
    queued: "等待后台发送",
    sending: "发送结果待确认",
    sent: "已发送",
    failed: "发送失败",
    unbound: "设置人未绑定飞书",
    unavailable: "设置人账号或权限待核对",
    unknown: "是否送达待核",
    obsolete: "来源已取消，本次不发送",
  };
  async function loadProgress(offset) {
    const token = state.token;
    const panel = dialog.querySelector("[data-progress]");
    if (!panel) return;
    const ticket = (state.progressSerial = (state.progressSerial || 0) + 1);
    const statusNode = panel.querySelector("[data-progress-status]");
    statusNode.textContent = "正在读取…";
    try {
      const data = await api(
        `/work/${state.kind}/${state.id}/progress?offset=${offset}`,
      );
      if (
        token !== state.token ||
        ticket !== state.progressSerial ||
        !panel.isConnected
      )
        return;
      statusNode.textContent = data.note;
      panel.querySelector("[data-progress-rows]").innerHTML =
        (data.rows || [])
          .map((row, index) => {
            const p = row.snapshot;
            return `<details class="uw-progress-row" ${index === 0 ? "open" : ""}><summary>${esc(p.title)} · ${esc(progressStates[row.state] || "结果未记录")}</summary><p>${esc(p.batch)}</p><p>${esc(p.quantity)}</p><p>该节点位置：${esc(p.location)}</p><p>结果：${esc(p.result)}</p><p>下一步：${esc(p.next)}</p><p class="uw-muted">节点跟进人：${esc(p.owner || "待安排")} · ${esc(time(row.at))}</p><p>通知给 ${esc(row.recipient_name)}：${esc(progressStates[row.state] || "结果未记录")}</p>${row.hint ? "<p class='uw-muted'>" + esc(row.hint) + "</p>" : ""}${row.can_retry ? (row.state === "unknown" ? '<label class="uw-progress-check"><input type="checkbox" id="uwReceiptCheck-' + row.id + '">已核对设置人，本条确实未收到</label>' : "") + '<p data-progress-retry-hint role="alert" class="uw-error" hidden></p><button type="button" data-write data-progress-retry="' + row.id + '">补发本条提醒</button>' : ""}</details>`;
          })
          .join("") ||
        "<p>暂时没有新的已登记节点。旧完成节点不补发；未登记的交接请现场核对。</p>";
      const nav = document.createElement("div");
      nav.className = "uw-actions";
      nav.innerHTML =
        '<button type="button" data-progress-refresh>刷新进度</button>' +
        (offset
          ? '<button type="button" data-progress-prev>上一页</button>'
          : "") +
        (data.has_more
          ? '<button type="button" data-progress-next>下一页</button>'
          : "");
      panel.querySelector("[data-progress-rows]").append(nav);
      panel.querySelector("[data-progress-refresh]").onclick = () =>
        loadProgress(offset);
      if (offset)
        panel.querySelector("[data-progress-prev]").onclick = () =>
          loadProgress(Math.max(0, offset - 30));
      if (data.has_more)
        panel.querySelector("[data-progress-next]").onclick = () =>
          loadProgress(offset + 30);
      panel.querySelectorAll("[data-progress-retry]").forEach((button) => {
        button.onclick = () => {
          const row = data.rows.find(
            (r) => r.id === Number(button.dataset.progressRetry),
          );
          const checked =
            panel.querySelector("#uwReceiptCheck-" + row.id)?.checked || false;
          if (row.state === "unknown" && !checked) {
            const hint = button.parentElement.querySelector(
              "[data-progress-retry-hint]",
            );
            hint.textContent =
              "请先核对设置人是否收到；确认未收到后再勾选补发。";
            hint.hidden = false;
            return;
          }
          send({
            path: `/work/${state.kind}/${state.id}/progress/${row.id}/retry`,
            body: {
              request_id: uuid(),
              version: row.version,
              confirmed_not_received: checked,
            },
          });
        };
      });
      locks();
    } catch (error) {
      if (
        token !== state.token ||
        ticket !== state.progressSerial ||
        !panel.isConnected
      )
        return;
      statusNode.textContent = "分工已读取，进度暂时读取失败：" + error.message;
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = "重试读取进度";
      retry.onclick = () => loadProgress(offset);
      panel.querySelector("[data-progress-rows]").replaceChildren(retry);
    }
  }
  async function loadDetail() {
    const token = state.token;
    state.busy = true;
    locks();
    try {
      const data = await api(`/work/${state.kind}/${state.id}`);
      if (token !== state.token) return;
      state.data = data;
      restore(data.current_user_id);
      state.readFailed = false;
      state.busy = false;
      paintDetail(data);
      if (!state.pending && !state.storageFailed) msg("");
    } catch (e) {
      if (token !== state.token) return;
      state.readFailed = true;
      msg(e.message, true);
      dialog.querySelector("[data-body]").innerHTML =
        '<button type="button" data-refresh>重试读取当前分工</button>';
      bind("[data-refresh]", loadDetail);
    } finally {
      if (token === state.token) {
        state.busy = false;
        locks();
      }
    }
  }
  async function openDetail(kind, id) {
    if (
      !["package", "po"].includes(kind) ||
      !Number.isSafeInteger(Number(id)) ||
      Number(id) <= 0
    )
      return;
    if (await begin("detail", { kind, id: Number(id) })) await loadDetail();
  }
  function personLabel(p) {
    return (
      `${p.name} · 待接手 ${p.pending} / 已接手 ${p.accepted}` +
      (p.feishu_ok === false
        ? " · 未绑定飞书"
        : p.feishu_ok === null
          ? " · 飞书绑定待核"
          : "")
    );
  }
  async function searchPeople() {
    const token = state.token,
      panel = dialog.querySelector("[data-picker]"),
      q = panel.querySelector("input").value.trim();
    const ticket = (state.peopleSerial = (state.peopleSerial || 0) + 1);
    state.peopleLoaded = false;
    panel.querySelector("[data-people-error]").textContent =
      "正在读取候选人员…";
    try {
      const result = await api(
        "/people?q=" + encodeURIComponent(q) + "&offset=" + state.peopleOffset,
      );
      if (
        token !== state.token ||
        ticket !== state.peopleSerial ||
        !panel.isConnected
      )
        return;
      if (!state.userId) restore(result.current_user_id);
      const select = panel.querySelector("select");
      select.innerHTML =
        '<option value="">' +
        (state.mode === "mark" ? "暂不安排" : "请选择另一位负责人") +
        "</option>";
      result.rows
        .filter((p) => p.id !== state.data?.assignment?.assignee_id)
        .forEach((p) => {
          const n = document.createElement("option");
          n.value = p.id;
          n.textContent = personLabel(p);
          select.append(n);
        });
      panel.querySelector("[data-people-error]").textContent = result.rows
        .length
        ? "工作量按仍在跟进的加急条数计算。"
        : "没有匹配且有质检权限的在职人员。";
      panel.querySelector("[data-next]").hidden = !result.has_more;
      panel.querySelector("[data-prev]").hidden = !state.peopleOffset;
      state.peopleLoaded = true;
      locks();
    } catch (e) {
      if (
        token !== state.token ||
        ticket !== state.peopleSerial ||
        !panel.isConnected
      )
        return;
      panel.querySelector("select").innerHTML =
        '<option value="">候选读取失败，请点查询重试</option>';
      panel.querySelector("[data-people-error]").textContent =
        "候选读取失败：" + e.message;
      state.peopleLoaded = false;
      locks();
    }
  }
  async function picker(mark) {
    const panel = dialog.querySelector("[data-picker]");
    panel.hidden = false;
    state.peopleOffset = 0;
    state.peopleLoaded = false;
    panel.innerHTML =
      '<label for="uwPersonQuery">搜索负责人</label><div class="uw-search"><input id="uwPersonQuery" maxlength="80" placeholder="姓名 / 账号"><button type="button" data-search>查询</button></div><label for="uwPerson">负责人' +
      (mark ? "（可以暂不安排）" : "") +
      '</label><select id="uwPerson"><option value="">正在读取…</option></select><p data-people-error class="uw-muted" role="status"></p><div class="uw-actions"><button type="button" data-prev hidden>上一页</button><button type="button" data-next hidden>下一页</button></div>' +
      (mark
        ? ""
        : '<button type="button" class="uw-primary" data-write data-confirm>确认转交／安排</button>');
    bind("[data-search]", () => {
      state.peopleOffset = 0;
      searchPeople();
    });
    bind("[data-next]", () => {
      state.peopleOffset += 50;
      searchPeople();
    });
    bind("[data-prev]", () => {
      state.peopleOffset = Math.max(0, state.peopleOffset - 50);
      searchPeople();
    });
    bind("[data-confirm]", () => {
      const id = Number(panel.querySelector("select").value);
      if (!id) return msg("请选择另一位负责人。", true);
      send({
        path: `/work/${state.kind}/${state.id}`,
        body: {
          request_id: uuid(),
          version: state.data.assignment.version,
          action: "assign",
          assignee_id: id,
        },
      });
    });
    await searchPeople();
  }
  async function markPackage(packageId, onSaved) {
    if (!(await begin("mark", { packageId, onSaved }))) return;
    dialog.querySelector("[data-body]").innerHTML =
      '<p>只标记当前这一箱；负责人负责跟进，不代记取件或开工。</p><label for="uwReason">加急原因（选填）</label><textarea id="uwReason" rows="2" maxlength="500"></textarea><div data-picker></div><p class="uw-muted">暂不安排会保留为“待安排”，不通知原固定名单。</p><button type="button" class="uw-primary" data-write data-mark>保存本箱加急</button>';
    bind("[data-mark]", () => {
      if (!state.userId) return msg("请先读取人员与当前账号后再保存。", true);
      const owner = Number(dialog.querySelector("#uwPerson").value) || null;
      if (owner && !state.peopleLoaded)
        return msg("请先重新读取候选人员。", true);
      send({
        path: `/api/purchase-warehouse/qc/packages/${packageId}/urgent`,
        body: {
          request_id: uuid(),
          reason: dialog.querySelector("#uwReason").value.trim() || null,
          assignee_id: owner,
        },
      });
    });
    await picker(true);
    locks();
  }
  async function send(request, retry = false) {
    if (
      state.busy ||
      state.storageFailed ||
      state.readFailed ||
      (!retry && state.pending)
    )
      return;
    const pending = retry ? state.pending : request;
    if (!pending || !remember(pending)) return;
    state.busy = true;
    locks();
    try {
      const result = await api(pending.path, "POST", pending.body);
      if (!remember(null)) return;
      await saved(result);
    } catch (e) {
      if (e.status && e.status < 500) {
        remember(null);
        state.readFailed = e.status === 409;
        msg(
          e.message + (e.status === 409 ? "。请刷新当前分工后再操作。" : ""),
          true,
        );
      } else msg(e.message + "。原请求保留，请核对上次结果。", true);
    } finally {
      state.busy = false;
      locks();
    }
  }
  async function saved(result) {
    state.busy = false;
    if (result.flag_id) {
      const callback =
        state.mode === "mark" && result.package_id === state.packageId
          ? state.onSaved
          : null;
      state.mode = "detail";
      state.kind = "package";
      state.id = result.flag_id;
      await loadDetail();
      if (callback && !state.readFailed)
        await callback({
          ...result,
          urgent: state.data.source.active,
          flag_id: state.data.source.active ? result.flag_id : null,
        });
    } else if (result.source) {
      state.mode = "detail";
      state.kind = result.source.kind;
      state.id = result.source.id;
      await loadDetail();
    } else if (state.mode === "detail") await loadDetail();
    else await loadList();
    if (!state.pending && !state.readFailed)
      msg(
        result.replayed
          ? "原请求已保存，下面显示重新读取的当前分工。"
          : "已保存，下面显示当前分工与进度。",
      );
    options.onChanged?.();
  }
  async function check() {
    if (state.busy || !state.pending) return;
    state.busy = true;
    locks();
    try {
      const result = await api(
        "/work-requests/" + encodeURIComponent(state.pending.body.request_id),
      );
      if (result.found) {
        if (!remember(null)) return;
        await saved(result.result);
      } else {
        state.retryable = true;
        msg("暂未查到已保存回执，可按原内容重试。请勿重新提交另一笔。");
      }
    } catch (e) {
      msg("核对失败：" + e.message + "。原请求继续保留。", true);
    } finally {
      state.busy = false;
      locks();
    }
  }
  async function loadList() {
    const token = state.token;
    state.busy = true;
    locks();
    try {
      const data = await api(
        "/assignments?view=" + state.view + "&offset=" + state.offset,
      );
      if (token !== state.token) return;
      restore(data.current_user_id);
      state.readFailed = false;
      const body = dialog.querySelector("[data-body]");
      body.innerHTML =
        '<div class="uw-actions"><button type="button" data-view="assigned">分给我的</button><button type="button" data-view="created">我设置的</button>' +
        (data.can_manage
          ? '<button type="button" data-view="all">全部分工</button>'
          : "") +
        '<button type="button" data-refresh>刷新</button></div><p class="uw-muted">' +
        {
          assigned: "分给我的加急",
          created: "我设置的加急",
          all: "全部仍在跟进的人工加急",
        }[state.view] +
        "</p>" +
        (data.rows.length
          ? data.rows
              .map(
                (r, i) =>
                  `<div class="uw-list-row"><b>${esc(r.source.label)} · ${esc(r.source.scope)}</b><p>${esc(r.assignment.assignee_name || "负责人待安排")} · ${status(r.assignment)}</p><p class="uw-muted">${esc(r.source.reason || "原因未填")}</p><button type="button" data-open="${i}">查看分工与进度${r.can_accept ? "／接手" : r.can_assign ? "／转交" : ""}</button></div>`,
              )
              .join("")
          : "<p>本页没有仍在跟进的加急事项。</p>") +
        '<div class="uw-actions">' +
        (state.offset
          ? '<button type="button" data-prev>上一页</button>'
          : "") +
        (data.has_more
          ? '<button type="button" data-next>下一页</button>'
          : "") +
        "</div>";
      body.querySelectorAll("[data-view]").forEach(
        (b) =>
          (b.onclick = () => {
            state.view = b.dataset.view;
            state.offset = 0;
            loadList();
          }),
      );
      body.querySelectorAll("[data-open]").forEach(
        (b) =>
          (b.onclick = () => {
            const s = data.rows[Number(b.dataset.open)].source;
            openDetail(s.kind, s.id);
          }),
      );
      bind("[data-prev]", () => {
        state.offset = Math.max(0, state.offset - 50);
        loadList();
      });
      bind("[data-next]", () => {
        state.offset += 50;
        loadList();
      });
      bind("[data-refresh]", loadList);
      if (!state.pending && !state.storageFailed) msg("");
    } catch (e) {
      if (token !== state.token) return;
      state.readFailed = true;
      msg(e.message, true);
      dialog.querySelector("[data-body]").innerHTML =
        '<button type="button" data-refresh>重试读取</button>';
      bind("[data-refresh]", loadList);
    } finally {
      if (token === state.token) {
        state.busy = false;
        locks();
      }
    }
  }
  async function openList() {
    if (await begin("list", { view: "assigned", offset: 0 })) await loadList();
  }
  root.WarehouseUrgencyWork = {
    configure: (value) => {
      options = value || {};
    },
    openList,
    openDetail,
    markPackage,
    status,
    notification,
  };
})(typeof window !== "undefined" ? window : globalThis);
