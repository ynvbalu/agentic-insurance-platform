(() => {
  const header = document.querySelector(".topbar nav, .page > .brand");
  if (!header) return;
  const form = document.createElement("form");
  form.method = "post";
  form.action = "/auth/logout";
  form.style.cssText = "display:inline-block;margin-left:1em";
  const button = document.createElement("button");
  button.type = "submit";
  button.textContent = "Sign out";
  button.style.cssText = "font-size:14px;cursor:pointer";
  form.append(button);
  form.addEventListener("submit", () => {
    localStorage.removeItem("claims_demo_role");
    localStorage.removeItem("claims_session_id");
    sessionStorage.removeItem("claims_start_id");
  });
  header.append(form);
})();
