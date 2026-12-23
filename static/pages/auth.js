"use strict";

const alertBox = document.getElementById("auth-alert");
const showAlert = (msg, kind = "error") => {
  alertBox.className = `alert ${kind}`;
  alertBox.textContent = msg;
  alertBox.hidden = false;
};

document.querySelectorAll("[data-toggle]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const input = document.getElementById(btn.dataset.toggle);
    if (!input) return;
    const isPw = input.type === "password";
    input.type = isPw ? "text" : "password";
    btn.textContent = isPw ? "HIDE" : "SHOW";
  });
});

const roleGrid = document.getElementById("role-grid");
if (roleGrid) {
  roleGrid.addEventListener("change", () => {
    roleGrid.querySelectorAll(".role-opt").forEach((lbl) => {
      lbl.classList.toggle("selected", lbl.querySelector("input").checked);
    });
  });
}

const pwInput = document.getElementById("password");
const pwBars = document.getElementById("pw-bars");
if (pwInput && pwBars) {
  bindPasswordStrength(pwInput, pwBars, document.getElementById("pw-rules"), document.getElementById("pw-label"));
}

const loginForm = document.getElementById("login-form");
if (loginForm) {
  api("/api/auth/me").then((d) => { if (d.authenticated) location.href = safeNext(); }).catch(() => {});
  loginForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("submit-btn");
    btn.disabled = true;
    alertBox.hidden = true;
    try {
      await api("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: loginForm.email.value, password: loginForm.password.value }),
      });
      location.href = safeNext("/overview");
    } catch (err) {
      showAlert(err.message);
    } finally {
      btn.disabled = false;
    }
  });
}

const registerForm = document.getElementById("register-form");
if (registerForm) {
  registerForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("submit-btn");
    alertBox.hidden = true;
    if (registerForm.password.value !== registerForm.confirm.value) {
      showAlert("Passwords do not match.");
      return;
    }
    btn.disabled = true;
    try {
      const role = registerForm.querySelector('input[name="role"]:checked')?.value || "analyst";
      const data = await api("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: registerForm.name.value,
          email: registerForm.email.value,
          password: registerForm.password.value,
          requested_role: role,
        }),
      });
      if (data.note) {
        showAlert(data.note, "warn");
        setTimeout(() => { location.href = "/overview"; }, 1400);
      } else {
        location.href = "/overview";
      }
    } catch (err) {
      showAlert(err.message);
    } finally {
      btn.disabled = false;
    }
  });
}

const forgotForm = document.getElementById("forgot-form");
if (forgotForm) {
  forgotForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("submit-btn");
    btn.disabled = true;
    alertBox.hidden = true;
    try {
      const data = await api("/api/auth/forgot-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: forgotForm.email.value }),
      });
      showAlert(data.message, "success");
    } catch (err) {
      showAlert(err.message);
    } finally {
      btn.disabled = false;
    }
  });
}

const resetForm = document.getElementById("reset-form");
if (resetForm) {
  const urlToken = new URLSearchParams(location.search).get("token") || "";
  const tokenInput = document.getElementById("token");
  const tokenStatus = document.getElementById("token-status");
  const tokenPill = document.getElementById("token-pill");
  if (urlToken) {
    tokenInput.value = urlToken;
    document.getElementById("token-field").hidden = true;
    tokenStatus.textContent = "Token loaded from recovery link";
    tokenPill.textContent = "Ready";
    tokenPill.className = "pill ok";
  } else {
    tokenStatus.textContent = "Enter token from python -m app.manage reset-link";
  }
  resetForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    alertBox.hidden = true;
    if (resetForm.password.value !== resetForm.confirm.value) {
      showAlert("Passwords do not match.");
      return;
    }
    const btn = document.getElementById("submit-btn");
    btn.disabled = true;
    try {
      const data = await api("/api/auth/reset-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: tokenInput.value, password: resetForm.password.value }),
      });
      showAlert(data.message, "success");
      resetForm.reset();
    } catch (err) {
      showAlert(err.message);
    } finally {
      btn.disabled = false;
    }
  });
}
