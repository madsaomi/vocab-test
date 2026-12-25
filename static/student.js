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
      audio.pause(); // restart cleanly so the right button lights up
      audio.currentTime = 0;
      audio.playbackRate = Number(btn.getAttribute("data-rate")) || 1;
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
      audio.addEventListener("play", function () {
        if (audio.playbackRate === (Number(btn.getAttribute("data-rate")) || 1)) btn.setAttribute("data-playing", "1");
      });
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

    function setHidden(element, isHidden) {
      if (!element) return;
      if (isHidden) element.setAttribute("hidden", "");
      else element.removeAttribute("hidden");
    }

    function show(next) {
      Array.prototype.forEach.call(root.querySelectorAll("audio"), function (a) { a.pause(); });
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
      setHidden(nextBtn, last);
      setHidden(finish, !last);
      setHidden(prevBtn, index === 0);
    }

    if (nextBtn) nextBtn.addEventListener("click", function () { show(index + 1); window.scrollTo(0, 0); });
    if (prevBtn) prevBtn.addEventListener("click", function () { show(index - 1); window.scrollTo(0, 0); });

    var links = document.querySelectorAll("[data-deck-goto]");
    Array.prototype.forEach.call(links, function (link) {
      link.addEventListener("click", function (event) {
        var pos = parseInt(link.getAttribute("data-deck-goto"), 10);
        if (!Number.isInteger(pos)) return;
        event.preventDefault();
        show(pos - 1);
        var list = link.closest("details");
        if (list) list.open = false;
        cards[index].tabIndex = -1;
        cards[index].focus({ preventScroll: true });
        window.scrollTo(0, 0);
      });
    });

    document.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
      var tag = event.target && event.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (event.key === "ArrowRight") { show(index + 1); }
      else if (event.key === "ArrowLeft") { show(index - 1); }
    });

    var hash = /^#word-(\d+)$/.exec(window.location.hash || "");
    show(hash ? parseInt(hash[1], 10) - 1 : 0);
  }

  function initLetters() {
    document.querySelectorAll("[data-letter]").forEach(function (button) {
      button.addEventListener("click", function () {
        var input = document.getElementById("answer");
        input.setRangeText(button.getAttribute("data-letter"), input.selectionStart, input.selectionEnd, "end");
        input.dispatchEvent(new Event("input", { bubbles: true })); // keeps the saved draft in step
        input.focus();
      });
    });
  }

  function initWait() {
    var label = document.querySelector("[data-wait-seconds]");
    if (!label) return;
    // An end time, not a counter: phones pause timers while the screen is off.
    var end = Date.now() + parseInt(label.getAttribute("data-wait-seconds"), 10) * 1000;
    var timer = setInterval(function () {
      var left = Math.ceil((end - Date.now()) / 1000);
      if (left <= 0) { clearInterval(timer); window.location.reload(); return; }
      label.textContent = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
    }, 1000);
  }

  function init() {
    initWait();
    initAudio();
    initDeck();
    initLetters();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
