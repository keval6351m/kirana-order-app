(() => {
  const PHONE_REGEX = /^\d{10}$/;

  const pathParts = window.location.pathname.split("/").filter(Boolean);
  const storeSlug = pathParts.length >= 2 ? decodeURIComponent(pathParts[1]) : "";

  const storeNameEl = document.getElementById("store-name");
  const gateStoreNameEl = document.getElementById("gate-store-name");
  const phoneBadgeEl = document.getElementById("phone-badge");
  const changePhoneBtn = document.getElementById("change-phone-btn");

  const phoneGate = document.getElementById("phone-gate");
  const phoneForm = document.getElementById("phone-form");
  const phoneInput = document.getElementById("phone-input");
  const phoneError = document.getElementById("phone-error");

  const chatShell = document.getElementById("chat-shell");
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

  function addBubble(text, kind) {
    const bubble = document.createElement("div");
    bubble.className = "bubble " + kind;
    bubble.textContent = text;
    chatMessages.appendChild(bubble);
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
    sendBtn.textContent = sending ? "..." : "Send";
  }

  async function loadStoreInfo() {
    if (!storeSlug) return;
    try {
      const res = await fetch(`/api/stores/${encodeURIComponent(storeSlug)}`);
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.name) {
        storeNameEl.textContent = data.name;
        gateStoreNameEl.textContent = data.name;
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

  phoneForm.addEventListener("submit", (e) => {
    e.preventDefault();
    clearPhoneError();
    const raw = phoneInput.value.trim();
    if (!PHONE_REGEX.test(raw)) {
      showPhoneError("Please enter a valid 10-digit phone number (digits only).");
      return;
    }
    activePhone = raw;
    phoneBadgeEl.textContent = `Phone: ${activePhone}`;
    phoneBadgeEl.classList.remove("hidden");
    changePhoneBtn.classList.remove("hidden");
    phoneGate.classList.add("hidden");
    chatShell.classList.remove("hidden");

    chatMessages.replaceChildren();
    pendingRetry = null;
    setRetryVisible(false);
    addBubble("Welcome! Send your order in English, Hindi, or Hinglish (e.g. '2 kg sugar', '1 litre doodh').", "bubble-bot");
    msgInput.focus();
  });

  changePhoneBtn.addEventListener("click", () => {
    activePhone = "";
    pendingRetry = null;
    setRetryVisible(false);
    phoneBadgeEl.classList.add("hidden");
    changePhoneBtn.classList.add("hidden");
    chatShell.classList.add("hidden");
    phoneGate.classList.remove("hidden");
    msgInput.value = "";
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
