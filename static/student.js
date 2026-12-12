/* Ученические экраны: кнопки «Послушать» и одна карточка слова на экран. Без inline-кода, без внешних ресурсов. */
(function () {
  "use strict";

  document.documentElement.classList.add("js");
  if (document.body) document.body.classList.add("js");

  /* ▶ Послушать: запускает существующий <audio> (data-audio-play = id элемента). */
  function playButtonClick(event) {
    var btn = event.target.closest ? event.target.closest("[data-audio-play]") : null;
    if (!btn) return;
    var audio = document.getElementById(btn.getAttribute("data-audio-play"));
    if (!audio) return;
    event.preventDefault();
    try {
      audio.currentTime = 0;
      var p = audio.play();
      if (p && typeof p.catch === "function") p.catch(function () {});
    } catch (_err) {
      // Воспроизведение недоступно: ничего не делаем.
    }
  }

  function initAudio() {
    document.addEventListener("click", playButtonClick);
    var buttons = document.querySelectorAll("[data-audio-play]");
    Array.prototype.forEach.call(buttons, function (btn) {
      var audio = document.getElementById(btn.getAttribute("data-audio-play"));
      if (!audio) return;
      audio.addEventListener("play", function () { btn.setAttribute("data-playing", "1"); });
      audio.addEventListener("ended", function () { btn.removeAttribute("data-playing"); });
      audio.addEventListener("pause", function () { btn.removeAttribute("data-playing"); });
    });
  }

  /* Изучение: показываем по одной карточке; без JS видны все. */
  function initDeck() {
    var root = document.querySelector("[data-deck]");
    if (!root) return;
    var cards = root.querySelectorAll("[data-deck-card]");
    if (cards.length < 1) return;
    var nextBtn = document.querySelector("[data-deck-next]");
    var prevBtn = document.querySelector("[data-deck-prev]");
    var finish = document.querySelector("[data-deck-finish]");
    var dots = root.querySelector("[data-deck-dots]");
    var index = 0;

    root.classList.add("is-deck");
    document.body.classList.add("is-deck-page");

    if (dots) {
      for (var i = 0; i < cards.length; i += 1) {
        dots.appendChild(document.createElement("li"));
      }
      dots.removeAttribute("hidden");
    }

    function show(next, moveFocus) {
      index = Math.max(0, Math.min(cards.length - 1, next));
      Array.prototype.forEach.call(cards, function (card, n) {
        if (n === index) {
          card.setAttribute("data-active", "1");
        } else {
          card.removeAttribute("data-active");
        }
      });
      if (dots) {
        Array.prototype.forEach.call(dots.children, function (dot, n) {
          dot.className = n === index ? "is-current" : (n < index ? "is-done" : "");
        });
      }
      var last = index === cards.length - 1;
      if (nextBtn) { if (last) nextBtn.setAttribute("hidden", ""); else nextBtn.removeAttribute("hidden"); }
      if (finish) { if (last) finish.removeAttribute("hidden"); else finish.setAttribute("hidden", ""); }
      if (prevBtn) { if (index === 0) prevBtn.setAttribute("hidden", ""); else prevBtn.removeAttribute("hidden"); }
      if (moveFocus) {
        var target = last ? finish : nextBtn;
        if (target && typeof target.focus === "function") target.focus({ preventScroll: true });
      }
    }

    if (nextBtn) nextBtn.addEventListener("click", function () { show(index + 1, false); window.scrollTo(0, 0); });
    if (prevBtn) prevBtn.addEventListener("click", function () { show(index - 1, false); window.scrollTo(0, 0); });

    var links = document.querySelectorAll("[data-deck-goto]");
    Array.prototype.forEach.call(links, function (link) {
      link.addEventListener("click", function (event) {
        var pos = parseInt(link.getAttribute("data-deck-goto"), 10);
        if (!Number.isInteger(pos)) return;
        event.preventDefault();
        show(pos - 1, false);
        window.scrollTo(0, 0);
      });
    });

    document.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      var tag = event.target && event.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (event.key === "ArrowRight") { show(index + 1, false); }
      else if (event.key === "ArrowLeft") { show(index - 1, false); }
    });

    var hash = /^#word-(\d+)$/.exec(window.location.hash || "");
    show(hash ? parseInt(hash[1], 10) - 1 : 0, false);
  }

  function init() {
    initAudio();
    initDeck();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
