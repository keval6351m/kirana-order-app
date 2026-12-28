(() => {
  const form = document.getElementById("store-code-form");
  const codeInput = document.getElementById("store-code-input");
  const openBtn = document.getElementById("open-store-btn");
  const errBox = document.getElementById("code-error");

  const ownerPrimaryLink = document.getElementById("owner-primary-link");
  const ownerSignupLink = document.getElementById("owner-signup-link");
  const ownerCardDesc = document.getElementById("owner-card-desc");

  function showError(msg) {
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
  }

  function clearError() {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }

  async function checkOwnerSession() {
    try {
      const res = await fetch("/api/owner/me", { credentials: "same-origin" });
      if (!res.ok) return;
      const me = await res.json();
      if (me && me.name) {
        ownerPrimaryLink.href = "/owner";
        ownerPrimaryLink.textContent = "Open Dashboard";
        ownerCardDesc.textContent = `Signed in as ${me.name}. Go straight to your dashboard.`;
        ownerSignupLink.classList.add("hidden");
      }
    } catch (_err) {
      // Leave default Login / Signup links when not logged in.
    }
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearError();

    const code = codeInput.value.trim().toLowerCase();
    if (!code) {
      showError("Please enter a store code.");
      return;
    }

    openBtn.disabled = true;
    try {
      const res = await fetch(`/api/stores/${encodeURIComponent(code)}`);
      if (!res.ok) {
        showError("Store not found. Please check the store code and try again.");
        return;
      }
      window.location.href = `/s/${encodeURIComponent(code)}`;
    } catch (_err) {
      showError("Could not check store right now. Please try again.");
    } finally {
      openBtn.disabled = false;
    }
  });

  checkOwnerSession();
})();
