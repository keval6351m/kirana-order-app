(() => {
  const PHONE_REGEX = /^\d{10}$/;
  const SVG_NS = "http://www.w3.org/2000/svg";

  const pathParts = window.location.pathname.split("/").filter(Boolean);
  const storeSlug = pathParts.length >= 2 ? decodeURIComponent(pathParts[1]) : "";

  const welcomeScreen = document.getElementById("welcome-screen");
  const welcomeStoreNameEl = document.getElementById("welcome-store-name");
  const goPhoneBtn = document.getElementById("go-phone-btn");

  const phoneGate = document.getElementById("phone-gate");
  const backToWelcomeBtn = document.getElementById("back-to-welcome-btn");
  const gateStoreNameEl = document.getElementById("gate-store-name");
  const phoneForm = document.getElementById("phone-form");
  const phoneInput = document.getElementById("phone-input");
  const phoneError = document.getElementById("phone-error");

  const chatShell = document.getElementById("chat-shell");
  const storeNameEl = document.getElementById("store-name");
  const phoneBadgeEl = document.getElementById("phone-badge");
  const changePhoneBtn = document.getElementById("change-phone-btn");
  const chatMessages = document.getElementById("chat-messages");
  const chatForm = document.getElementById("chat-form");
  const msgInput = document.getElementById("msg-input");
  const sendBtn = document.getElementById("send-btn");

  const retryBar = document.getElementById("retry-bar");
  const retryText = document.getElementById("retry-text");
  const retryBtn = document.getElementById("retry-btn");

  let activePhone = "";
  let inFlight = false;
  // Keeps { id, text } when a request fails so resending reuses the exact same id.
  let pendingRetry = null;

  function makeMessageId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return "web-" + window.crypto.randomUUID();
    }
    return "web-" + Date.now() + "-" + Math.random().toString(36).slice(2, 10);
  }

  function formatTimestamp(date) {
    try {
      return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    } catch (_err) {
      const h = date.getHours();
      const m = String(date.getMinutes()).padStart(2, "0");
      return `${h}:${m}`;
    }
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs).forEach((k) => node.setAttribute(k, attrs[k]));
    return node;
  }

  function createCartAvatar() {
    const wrap = document.createElement("div");
    wrap.className = "bot-avatar";
    wrap.setAttribute("aria-hidden", "true");
    const svg = svgEl("svg", {
      width: "16",
      height: "16",
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "2.2",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    });
    svg.appendChild(svgEl("circle", { cx: "9", cy: "21", r: "1" }));
    svg.appendChild(svgEl("circle", { cx: "20", cy: "21", r: "1" }));
    svg.appendChild(
      svgEl("path", { d: "M1 1h4l2.68 13.39a2 2 0 0 0 2 1.61h9.72a2 2 0 0 0 2-1.61L23 6H6" })
    );
    wrap.appendChild(svg);
    return wrap;
  }

  function createCheckTicks() {
    const svg = svgEl("svg", {
      width: "13",
      height: "13",
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "2.4",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": "true",
    });
    svg.appendChild(svgEl("polyline", { points: "18 6 9 17 4 12" }));
    return svg;
  }

  function createSendIcon() {
    const svg = svgEl("svg", {
      width: "20",
      height: "20",
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "2.2",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": "true",
    });
    svg.appendChild(svgEl("line", { x1: "22", y1: "2", x2: "11", y2: "13" }));
    svg.appendChild(svgEl("polygon", { points: "22 2 15 22 11 13 2 9 22 2" }));
    return svg;
  }

  function showScreen(name) {
    welcomeScreen.classList.toggle("hidden", name !== "welcome");
    phoneGate.classList.toggle("hidden", name !== "phone");
    chatShell.classList.toggle("hidden", name !== "chat");
  }

  function addBubble(text, kind) {
    const isUser = kind === "bubble-user";
    const row = document.createElement("div");
    row.className = "msg-row " + (isUser ? "msg-row-user" : "msg-row-bot");

    if (!isUser) {
      row.appendChild(createCartAvatar());
    }

    const bubble = document.createElement("div");
    bubble.className = "bubble " + kind;

    const p = document.createElement("p");
    p.className = "bubble-text";
    p.textContent = text;
    bubble.appendChild(p);

    const meta = document.createElement("div");
    meta.className = "bubble-meta";
    const timeEl = document.createElement("span");
    timeEl.textContent = formatTimestamp(new Date());
    meta.appendChild(timeEl);
    if (isUser) {
      meta.appendChild(createCheckTicks());
    }
    bubble.appendChild(meta);

    row.appendChild(bubble);
    chatMessages.appendChild(row);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return bubble;
  }

  function showPhoneError(msg) {
    phoneError.textContent = msg;
    phoneError.classList.remove("hidden");
  }

  function clearPhoneError() {
    phoneError.textContent = "";
    phoneError.classList.add("hidden");
  }

  function setRetryVisible(visible, label) {
    if (visible) {
      retryText.textContent = label || "Could not send. Retry uses the same message ID.";
      retryBar.classList.remove("hidden");
    } else {
      retryBar.classList.add("hidden");
    }
  }

  function setSending(sending) {
    inFlight = sending;
    sendBtn.disabled = sending;
    retryBtn.disabled = sending;
    msgInput.disabled = sending;
    sendBtn.replaceChildren();
    if (sending) {
      const dots = document.createElement("span");
      dots.textContent = "...";
      sendBtn.appendChild(dots);
    } else {
      sendBtn.appendChild(createSendIcon());
    }
  }

  async function loadStoreInfo() {
    if (!storeSlug) return;
    try {
      const res = await fetch(`/api/stores/${encodeURIComponent(storeSlug)}`);
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.name) {
        welcomeStoreNameEl.textContent = data.name;
        gateStoreNameEl.textContent = data.name;
        storeNameEl.textContent = data.name;
        document.title = `${data.name} - Order Chat`;
      }
    } catch (_err) {
      // Keep default header text if store metadata fetch fails briefly.
    }
  }

  async function sendMessage(text) {
    if (inFlight || !activePhone || !storeSlug) return;

    const cleanText = text.trim();
    if (!cleanText) return;

    // Reuse the same id when resending the exact failed message so orders never double.
    let msgId;
    let shouldAppendUserBubble = true;
    if (pendingRetry && pendingRetry.text === cleanText) {
      msgId = pendingRetry.id;
      shouldAppendUserBubble = false;
    } else {
      msgId = makeMessageId();
      pendingRetry = null;
    }

    setRetryVisible(false);
    setSending(true);
    if (shouldAppendUserBubble) {
      addBubble(cleanText, "bubble-user");
    }

    try {
      const res = await fetch("/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          id: msgId,
          store: storeSlug,
          from: activePhone,
          text: cleanText,
        }),
      });
      if (!res.ok) {
        let errDetail = "Could not send message. Please tap Retry.";
        try {
          const errData = await res.json();
          if (errData && errData.detail) errDetail = String(errData.detail);
        } catch (_parseErr) {
          // Use generic retry prompt.
        }
        throw new Error(errDetail);
      }

      const data = await res.json();
      if (!data || typeof data.reply !== "string") {
        throw new Error("Invalid server response. Please tap Retry.");
      }

      pendingRetry = null;
      msgInput.value = "";
      addBubble(data.reply, "bubble-bot");
    } catch (err) {
      pendingRetry = { id: msgId, text: cleanText };
      msgInput.value = cleanText;
      setRetryVisible(true, `${err.message} Tap Retry to resend safely.`);
    } finally {
      setSending(false);
      msgInput.focus();
    }
  }

  goPhoneBtn.addEventListener("click", () => {
    clearPhoneError();
    showScreen("phone");
    phoneInput.focus();
  });

  backToWelcomeBtn.addEventListener("click", () => {
    clearPhoneError();
    showScreen("welcome");
  });

  phoneForm.addEventListener("submit", (e) => {
    e.preventDefault();
    clearPhoneError();
    const raw = phoneInput.value.trim();
    if (!PHONE_REGEX.test(raw)) {
      showPhoneError("Please enter a valid 10-digit phone number (digits only).");
      return;
    }
    activePhone = raw;
    phoneBadgeEl.textContent = `• ${activePhone}`;
    phoneBadgeEl.classList.remove("hidden");
    showScreen("chat");

    chatMessages.replaceChildren();
    pendingRetry = null;
    setRetryVisible(false);
    addBubble(
      "Hello! How can I help you today?\nYou can ask like:\n• 2 kg sugar\n• 1 litre doodh\n• tel dena",
      "bubble-bot"
    );
    msgInput.focus();
  });

  changePhoneBtn.addEventListener("click", () => {
    activePhone = "";
    pendingRetry = null;
    setRetryVisible(false);
    phoneBadgeEl.classList.add("hidden");
    msgInput.value = "";
    showScreen("phone");
    phoneInput.focus();
  });

  chatForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendMessage(msgInput.value);
  });

  retryBtn.addEventListener("click", () => {
    if (pendingRetry) {
      sendMessage(pendingRetry.text);
    }
  });

  loadStoreInfo();
})();
