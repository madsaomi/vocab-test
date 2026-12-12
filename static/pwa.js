/* PWA service worker registration and cache cleanup on logout (SPEC §12). */
(function () {
  "use strict";

  function bindInstall(install) {
    if (!install) return;
    var button = install.querySelector("[data-install-button]");
    var help = install.querySelector("[data-install-help]");
    install.hidden = window.matchMedia("(display-mode: standalone)").matches || !!navigator.standalone;
    if (/iPhone|iPad|iPod/.test(navigator.userAgent) ||
        (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)) {
      help.textContent = "В Safari нажмите «Поделиться», затем «На экран Домой» и «Добавить».";
    }
    window.addEventListener("beforeinstallprompt", function (event) {
      event.preventDefault();
      help.hidden = true;
      button.hidden = false;
      button.onclick = async function () {
        button.hidden = true;
        try {
          await event.prompt();
          if ((await event.userChoice).outcome === "accepted") install.hidden = true;
        } catch (error) {
          // The browser can revoke the prompt. Keep manual instructions available.
        } finally {
          help.hidden = false;
          button.onclick = null;
        }
      };
    });
    window.addEventListener("appinstalled", function () { install.hidden = true; });
  }

  function bindConnection(banner) {
    if (!banner) return;
    var dismiss;
    function showConnection() {
      window.clearTimeout(dismiss);
      var offline = !navigator.onLine;
      banner.hidden = false;
      banner.textContent = offline ? "Нет сети. Проверьте подключение к интернету." : "Соединение восстановлено";
      banner.classList.toggle("reconnected", !offline);
      if (!offline) dismiss = window.setTimeout(function () { banner.hidden = true; }, 3500);
    }
    window.addEventListener("offline", showConnection);
    window.addEventListener("online", showConnection);
    if (!navigator.onLine) showConnection();
  }

  bindInstall(document.querySelector("[data-install]"));
  bindConnection(document.querySelector("[data-connection]"));

  var DRAFT_PREFIXES = ["sv_offline_draft_v1:", "sv_typing_draft_v1:"];
  var CLEAR_TIMEOUT_MS = 500;

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
  }

  function clearLocalDrafts() {
    try {
      var storage = window.localStorage;
      if (!storage) return;
      var keys = [];
      for (var i = 0; i < storage.length; i += 1) {
        var key = storage.key(i);
        if (!key) continue;
        for (var j = 0; j < DRAFT_PREFIXES.length; j += 1) {
          if (key.indexOf(DRAFT_PREFIXES[j]) === 0) {
            keys.push(key);
            break;
          }
        }
      }
      for (var k = 0; k < keys.length; k += 1) {
        storage.removeItem(keys[k]);
      }
    } catch (_err) {
      // Ignore storage access errors cleanly.
    }
  }

  function clearWindowCaches() {
    if (typeof window.caches === "undefined" || typeof window.caches.keys !== "function") {
      return Promise.resolve();
    }
    return window.caches.keys()
      .then(function (keys) {
        return Promise.all(keys
          .filter(function (key) { return key.startsWith("stanford-vocab-") && !key.startsWith("stanford-vocab-shell-"); })
          .map(function (key) { return window.caches.delete(key); }));
      })
      .catch(function () {});
  }

  function clearServiceWorkerCaches(deadlineMs) {
    if (!("serviceWorker" in navigator)) {
      return Promise.resolve();
    }
    var sw = navigator.serviceWorker;

    function getWorker() {
      if (sw.controller) {
        return Promise.resolve(sw.controller);
      }
      if (!sw.ready) {
        return Promise.resolve(null);
      }
      var remaining = Math.max(0, deadlineMs - Date.now());
      if (remaining === 0) {
        return Promise.resolve(null);
      }
      return new Promise(function (resolve) {
        var settled = false;
        var timer = window.setTimeout(function () {
          if (!settled) {
            settled = true;
            resolve(null);
          }
        }, remaining);

        sw.ready
          .then(function (reg) {
            if (!settled) {
              settled = true;
              window.clearTimeout(timer);
              resolve(reg && reg.active ? reg.active : null);
            }
          })
          .catch(function () {
            if (!settled) {
              settled = true;
              window.clearTimeout(timer);
              resolve(null);
            }
          });
      });
    }

    return getWorker().then(function (worker) {
      if (!worker) return;
      if (typeof MessageChannel === "undefined") {
        try {
          worker.postMessage({ type: "CLEAR_USER_CACHE" });
        } catch (_err) {
          // Ignore postMessage failure.
        }
        return;
      }

      var remaining = Math.max(0, deadlineMs - Date.now());
      return new Promise(function (resolve) {
        var channel = new MessageChannel();
        var settled = false;
        var timer = window.setTimeout(finish, remaining);

        function finish() {
          if (settled) return;
          settled = true;
          window.clearTimeout(timer);
          try {
            channel.port1.close();
            channel.port2.close();
          } catch (_err) {
            // Ignore close errors.
          }
          resolve();
        }

        channel.port1.onmessage = finish;
        try {
          worker.postMessage({ type: "CLEAR_USER_CACHE" }, [channel.port2]);
        } catch (_err) {
          finish();
        }
      });
    });
  }

  function clearUserCache() {
    clearLocalDrafts();
    var deadlineMs = Date.now() + CLEAR_TIMEOUT_MS;
    return Promise.all([
      clearServiceWorkerCaches(deadlineMs),
      clearWindowCaches(),
    ]).catch(function () {});
  }

  function bindLogoutForms() {
    var forms = document.querySelectorAll("form[data-logout-form]");
    for (var i = 0; i < forms.length; i += 1) {
      forms[i].addEventListener("submit", function (event) {
        var form = event.currentTarget;
        if (form.dataset.cacheCleared === "1") {
          return;
        }
        event.preventDefault();
        form.dataset.cacheCleared = "1";
        var submitBtn = form.querySelector('button[type="submit"]');
        if (submitBtn) {
          submitBtn.disabled = true;
        }
        clearUserCache().finally(function () {
          HTMLFormElement.prototype.submit.call(form);
        });
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindLogoutForms);
  } else {
    bindLogoutForms();
  }
})();
