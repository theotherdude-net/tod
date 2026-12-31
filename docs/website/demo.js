const player = document.getElementById("demo");
const poster = document.querySelector(".demo");
const message = document.getElementById("demo-error");

player.addEventListener("error", () => {
  player.hidden = true;
  player.removeAttribute("src");
  poster.hidden = false;
  message.hidden = false;
});

for (const link of document.querySelectorAll("[data-demo]")) {
  link.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (!player.src) {
      player.src = link.href;
      poster.hidden = true;
      message.hidden = true;
      player.hidden = false;
    }
    player.focus();
    player.scrollIntoView({ block: "nearest" });
    // Native controls remain available if the browser blocks playback.
    player.play().catch(() => {});
  });
}
