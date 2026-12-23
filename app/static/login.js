const text = {
  bad: "Wrong username or password.",
  locked: "Too many failed attempts. Wait five minutes and try again.",
}[new URLSearchParams(location.search).get("e")];
if (text) {
  const box = document.getElementById("error");
  box.textContent = text;
  box.hidden = false;
}
