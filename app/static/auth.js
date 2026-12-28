(() => {
  const errBox = document.getElementById("auth-error");
  const submitBtn = document.getElementById("submit-btn");
  const togglePwBtn = document.getElementById("toggle-pw-btn");
  const passwordInput = document.getElementById("password");

  function showError(msg) {
    errBox.textContent = msg;
    errBox.classList.remove("hidden");
  }

  function clearError() {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }

  if (togglePwBtn && passwordInput) {
    togglePwBtn.addEventListener("click", () => {
      const hidden = passwordInput.type === "password";
      passwordInput.type = hidden ? "text" : "password";
      togglePwBtn.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
    });
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
    let data = {};
    try {
      data = await res.json();
    } catch (_err) {
      data = {};
    }
    if (!res.ok) {
      throw new Error(data.detail || "Something went wrong. Please try again.");
    }
    return data;
  }

  const loginForm = document.getElementById("login-form");
  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearError();
      submitBtn.disabled = true;
      try {
        await postJson("/api/auth/login", {
          email: document.getElementById("email").value,
          password: passwordInput.value,
        });
        window.location.href = "/owner";
      } catch (err) {
        showError(err.message);
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  const signupForm = document.getElementById("signup-form");
  if (signupForm) {
    signupForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearError();
      submitBtn.disabled = true;
      try {
        await postJson("/api/auth/signup", {
          name: document.getElementById("name").value,
          email: document.getElementById("email").value,
          password: passwordInput.value,
        });
        window.location.href = "/owner";
      } catch (err) {
        showError(err.message);
      } finally {
        submitBtn.disabled = false;
      }
    });
  }
})();
