import { request } from "../shared/http";
import { control, element } from "../shared/dom";
import { getLanguage, setLanguage, t } from "../shared/i18n";
import { showErrorToast } from "../shared/toast";

export type Identity = { id?: string; username: string; role: "local" | "admin" | "annotator" };

export function setupSession(actions: {
  authenticated: (identity: Identity) => Promise<void>;
  signedOut: () => void;
}) {
  let loginMode: "login" | "register" = "login";
  let loginIsShared = true;
  const loginDialog = element<HTMLDialogElement>("login-dialog");
  const loginForm = element<HTMLFormElement>("login-form");
  const loginError = element("login-error");
  const loginModeButton = control("login-mode");
  const loginSubmit = control("login-submit");
  const loginLanguage = element<HTMLSelectElement>("login-language");
  loginLanguage.value = getLanguage();
  loginLanguage.onchange = () => setLanguage(loginLanguage.value);
  document.addEventListener("review-language-change", () => {
    loginLanguage.value = getLanguage();
    if (loginDialog.open && loginMode === "login") void refreshLoginAccounts().catch(() => undefined);
  });
  async function refreshLoginAccounts() {
    const accounts = await request<Array<{ username: string; display_name: string }>>("/api/auth/accounts");
    const accountSelect = element<HTMLSelectElement>("login-username");
    const selected = accountSelect.value;
    accountSelect.replaceChildren(new Option(t("Choose an account"), ""), ...accounts.map(account =>
      new Option(account.username, account.username),
    ));
    if (accounts.some(account => account.username === selected)) accountSelect.value = selected;
  }
  function setLoginMode(mode: "login" | "register") {
    loginMode = mode;
    const title = element("login-title");
    title.dataset.i18n = mode === "login" ? "Sign in" : "Create an account";
    title.textContent = t(title.dataset.i18n);
    element("login-username-label").hidden = mode !== "login";
    element("login-password-label").hidden = mode !== "login";
    element("register-display-name-label").hidden = mode !== "register";
    element("register-password-label").hidden = mode !== "register";
    const registerHint = element("register-hint");
    registerHint.hidden = mode !== "register";
    const registerHintKey = loginIsShared
      ? "Username is created from your display name. An admin must assign projects in shared mode."
      : "Username is created from your display name.";
    registerHint.dataset.i18n = registerHintKey;
    registerHint.textContent = t(registerHintKey);
    element<HTMLSelectElement>("login-username").required = mode === "login";
    element<HTMLInputElement>("login-password").required = mode === "login" && loginIsShared;
    element<HTMLInputElement>("register-display-name").required = mode === "register";
    element<HTMLInputElement>("register-password").required = mode === "register" && loginIsShared;
    loginModeButton.dataset.i18n = mode === "login" ? "Create an account" : "Back to sign in";
    loginModeButton.textContent = t(loginModeButton.dataset.i18n);
    loginSubmit.dataset.i18n = mode === "login" ? "Sign in" : "Create an account";
    loginSubmit.textContent = t(loginSubmit.dataset.i18n);
    loginError.hidden = true;
  }
  loginModeButton.onclick = () => {
    const mode = loginMode === "login" ? "register" : "login";
    setLoginMode(mode);
    if (mode === "login") void refreshLoginAccounts().catch(() => undefined);
  };
  let openLogin: Promise<void> | undefined;
  let signedIn = false;

  function showLogin() {
    openLogin ??= (async () => {
      try {
        const mode = await request<{ shared: boolean }>("/api/auth/mode");
        loginIsShared = mode.shared;
        setLoginMode(loginMode);
        await refreshLoginAccounts();
      } catch { /* The form remains available if account suggestions cannot load. */ }
      if (!loginDialog.open) loginDialog.showModal();
      element("login-username").focus();
    })().finally(() => { openLogin = undefined; });
    return openLogin;
  }

  async function startWorkspace(identity: Identity) {
    signedIn = true;
    loginDialog.close();
    await actions.authenticated(identity);
  }

  loginForm.onsubmit = async event => {
    event.preventDefault();
    loginError.hidden = true;
    loginSubmit.disabled = loginModeButton.disabled = true;
    try {
      const identity = loginMode === "login"
        ? await request<Identity>("/api/auth/login", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username: element<HTMLSelectElement>("login-username").value, password: element<HTMLInputElement>("login-password").value }),
        })
        : await request<Identity>("/api/auth/register", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ display_name: element<HTMLInputElement>("register-display-name").value,
            password: element<HTMLInputElement>("register-password").value || null }),
        });
      if (loginMode === "login") element<HTMLInputElement>("login-password").value = "";
      else element<HTMLInputElement>("register-password").value = "";
      await startWorkspace(identity);
    } catch (error) {
      if (loginDialog.open) {
        loginError.textContent = error instanceof Error ? error.message : String(error);
        loginError.hidden = false;
      } else showErrorToast(error);
    } finally {
      loginSubmit.disabled = loginModeButton.disabled = false;
    }
  };

  window.addEventListener("auth-required", () => {
    if (signedIn) {
      signedIn = false;
      actions.signedOut();
    }
    if (!loginDialog.open) void showLogin();
  });

  control("sign-out").onclick = async () => {
    try {
      await request("/api/auth/logout", { method: "POST" });
      window.location.reload();
    } catch (error) {
      showErrorToast(error);
    }
  };

  return async () => {
    try {
      await startWorkspace(await request<Identity>("/api/auth/me"));
    } catch (error) {
      if (!openLogin && !loginDialog.open) showErrorToast(error);
    }
  };
}
