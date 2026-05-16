// Single-page chat. SSE streamed via fetch + ReadableStream because
// EventSource doesn't support POST.

const chatEl = document.getElementById("chat");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send-btn");
const composer = document.getElementById("composer");
const roleSelect = document.getElementById("role-select");
const rolePill = document.getElementById("role-pill");
const resetBtn = document.getElementById("reset-btn");
const sessionFill = document.getElementById("session-fill");
const sessionAmt = document.getElementById("session-amt");
const totalFill = document.getElementById("total-fill");
const totalAmt = document.getElementById("total-amt");
const approvalModal = document.getElementById("approval-modal");
const approvalForm = document.getElementById("approval-form");
const approvalTitle = document.getElementById("approval-title");
const approvalReason = document.getElementById("approval-reason");
const approvalCodeEl = document.getElementById("approval-code");
const approvalErr = document.getElementById("approval-error");
const approvalCancel = document.getElementById("approval-cancel");

let pendingApproval = { purpose: "budget", retryMessage: null };
let SESSION_BUDGET = 5;
let TOTAL_BUDGET = 100;

async function refreshStatus() {
  const r = await fetch("/api/status");
  if (!r.ok) return;
  const s = await r.json();
  SESSION_BUDGET = s.session_budget_usd;
  TOTAL_BUDGET = s.total_budget_usd;
  rolePill.textContent = s.role;
  roleSelect.value = s.role;
  setBudgets(s.session_usd, s.total_usd);
  if (s.awaiting_approval) {
    sendBtn.disabled = true;
    inputEl.disabled = true;
    openApprovalModal({
      purpose: "budget",
      title: s.hard_capped
        ? "Total $100 budget reached"
        : "Session budget exceeded",
      reason: s.hard_capped
        ? `Total spent $${s.total_usd.toFixed(2)}. No further approvals possible.`
        : `Session spent $${s.session_usd.toFixed(2)} of $${SESSION_BUDGET}. Parent please approve the next $5 chunk.`,
    });
  }
}

function setBudgets(session_usd, total_usd) {
  sessionAmt.textContent = `$${session_usd.toFixed(2)}`;
  totalAmt.textContent = `$${total_usd.toFixed(2)}`;
  sessionFill.style.width = `${Math.min(100, (session_usd / SESSION_BUDGET) * 100)}%`;
  totalFill.style.width = `${Math.min(100, (total_usd / TOTAL_BUDGET) * 100)}%`;
}

function appendMsg(role, text) {
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  el.textContent = text;
  chatEl.appendChild(el);
  chatEl.scrollTop = chatEl.scrollHeight;
  return el;
}

function appendToolCard(id, name, input) {
  const el = document.createElement("details");
  el.className = "tool-card";
  el.id = `tool-${id}`;
  el.open = false;
  const summary = document.createElement("summary");
  summary.textContent = `🛠 ${name}(${formatArgs(input)})`;
  el.appendChild(summary);
  const pre = document.createElement("pre");
  pre.textContent = "(running...)";
  el.appendChild(pre);
  chatEl.appendChild(el);
  chatEl.scrollTop = chatEl.scrollHeight;
  return el;
}

function formatArgs(obj) {
  if (!obj) return "";
  return Object.entries(obj)
    .map(([k, v]) => {
      const s = typeof v === "string" ? v : JSON.stringify(v);
      return `${k}=${s.length > 40 ? s.slice(0, 37) + "..." : s}`;
    })
    .join(", ");
}

function openApprovalModal({ purpose, title, reason, retryMessage = null }) {
  pendingApproval = { purpose, retryMessage };
  approvalTitle.textContent = title;
  approvalReason.textContent = reason;
  approvalErr.textContent = "";
  approvalCodeEl.value = "";
  if (typeof approvalModal.showModal === "function") {
    approvalModal.showModal();
  }
}

approvalCancel.addEventListener("click", () => {
  approvalModal.close();
});

approvalForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  approvalErr.textContent = "";
  const code = approvalCodeEl.value.trim();
  if (!code) {
    approvalErr.textContent = "code required";
    return;
  }
  try {
    const r = await fetch("/api/approve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, purpose: pendingApproval.purpose }),
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({ detail: r.statusText }));
      approvalErr.textContent = err.detail || "rejected";
      return;
    }
    approvalModal.close();
    if (pendingApproval.purpose === "budget") {
      sendBtn.disabled = false;
      inputEl.disabled = false;
      appendMsg("system", "✓ approved. next $5 unlocked.");
      await refreshStatus();
    } else if (pendingApproval.purpose.startsWith("tool:")) {
      const toolName = pendingApproval.purpose.split(":", 2)[1];
      appendMsg(
        "system",
        `✓ ${toolName} armed. tell the questmaster to try again.`,
      );
      if (pendingApproval.retryMessage) {
        sendMessage(pendingApproval.retryMessage);
      }
    }
  } catch (e) {
    approvalErr.textContent = `error: ${e}`;
  }
});

resetBtn.addEventListener("click", async () => {
  if (!confirm("start a new conversation? (keeps budget state)")) return;
  await fetch("/api/reset_session", { method: "POST" });
  chatEl.innerHTML = "";
  appendMsg("system", "— new quest —");
});

roleSelect.addEventListener("change", () => {
  rolePill.textContent = roleSelect.value;
});

composer.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text) return;
  inputEl.value = "";
  sendMessage(text);
});

inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    composer.requestSubmit();
  }
});

async function sendMessage(text) {
  appendMsg("user", text);
  sendBtn.disabled = true;
  let botEl = null;
  let acc = "";
  let toolBlockedRetry = null;

  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ message: text, role: roleSelect.value }),
    });
    if (!r.ok || !r.body) {
      appendMsg("error", `request failed: ${r.status} ${r.statusText}`);
      return;
    }
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) !== -1) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        const evt = parseSSE(chunk);
        if (!evt) continue;
        const { event, data } = evt;
        if (event === "delta") {
          if (!botEl) botEl = appendMsg("bot", "");
          acc += data.text;
          botEl.textContent = acc;
          chatEl.scrollTop = chatEl.scrollHeight;
        } else if (event === "tool_use_start") {
          appendToolCard(data.id, data.name, data.input);
        } else if (event === "tool_use_result") {
          const card = document.getElementById(`tool-${data.id}`);
          if (card) {
            const pre = card.querySelector("pre");
            pre.textContent = data.content || "(ok)";
            if (data.is_error) card.classList.add("error");
            card.open = data.is_error;
          }
        } else if (event === "tool_blocked") {
          const card = document.getElementById(`tool-${data.id}`);
          if (card) {
            card.querySelector("pre").textContent = data.reason;
            card.classList.add("error");
            card.open = true;
          }
          toolBlockedRetry = { toolName: data.name, retryMessage: text };
        } else if (event === "turn_usage") {
          setBudgets(data.session_usd, data.total_usd);
        } else if (event === "budget_halt") {
          openApprovalModal({
            purpose: "budget",
            title: data.hard_capped
              ? "Total $100 budget reached"
              : "Session budget exceeded",
            reason: data.hard_capped
              ? `Total spent $${data.total_usd.toFixed(2)}.`
              : `Session spent $${data.session_usd.toFixed(2)}. Parent please approve the next $5 chunk.`,
          });
          inputEl.disabled = true;
        } else if (event === "safety_block") {
          if (botEl) botEl.textContent = data.replacement;
          else appendMsg("bot", data.replacement);
        } else if (event === "error") {
          appendMsg("error", data.message);
        } else if (event === "done") {
          // stream finished
        }
      }
    }
  } catch (e) {
    appendMsg("error", `stream error: ${e}`);
  } finally {
    sendBtn.disabled = false;
    inputEl.focus();
    if (toolBlockedRetry) {
      openApprovalModal({
        purpose: `tool:${toolBlockedRetry.toolName}`,
        title: `Approve ${toolBlockedRetry.toolName}?`,
        reason:
          `The questmaster wants to run ${toolBlockedRetry.toolName}. ` +
          "After approval, tell him to try again (e.g. 'go ahead').",
        retryMessage: null,
      });
    }
  }
}

function parseSSE(chunk) {
  const lines = chunk.split("\n");
  let event = "message";
  let dataLines = [];
  for (const line of lines) {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trim());
    }
  }
  if (!dataLines.length) return null;
  try {
    return { event, data: JSON.parse(dataLines.join("\n")) };
  } catch {
    return { event, data: dataLines.join("\n") };
  }
}

const loginModal = document.getElementById("login-modal");
const loginForm = document.getElementById("login-form");
const loginPw = document.getElementById("login-pw");
const loginErr = document.getElementById("login-error");

async function boot() {
  const r = await fetch("/api/status");
  if (r.status === 401) {
    loginModal.showModal();
    return;
  }
  await refreshStatus();
  appendMsg("system", "the questmaster awaits. what shall we build?");
}

loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  loginErr.textContent = "";
  const r = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: loginPw.value }),
  });
  if (!r.ok) {
    loginErr.textContent = "wrong password";
    return;
  }
  loginModal.close();
  await refreshStatus();
  appendMsg("system", "the questmaster awaits. what shall we build?");
});

boot();
