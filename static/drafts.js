/* Offline and typing answer drafts for written question forms (SPEC §12).
 * Port of src/lib/offline-drafts.ts + WrittenAnswer draft handling + PwaRegister online sync.
 * Uses prefixes sv_offline_draft_v1: and sv_typing_draft_v1: (cleared on logout by static/pwa.js).
 */
(function () {
  "use strict";

  var OFFLINE_DRAFT_PREFIX = "sv_offline_draft_v1:";
  var TYPING_DRAFT_PREFIX = "sv_typing_draft_v1:";

  var FORBIDDEN_ANSWER_KEYS = [
    "word",
    "expected",
    "correct_spelling",
    "audio",
    "reference_audio",
    "verdict",
  ];
  var FORBIDDEN_KEY_SET = Object.create(null);
  for (var fk = 0; fk < FORBIDDEN_ANSWER_KEYS.length; fk += 1) {
    FORBIDDEN_KEY_SET[FORBIDDEN_ANSWER_KEYS[fk]] = true;
  }

  var VALID_SESSION_KINDS = { check: true, followup: true, review: true };
  var VALID_STEPS = {
    write: true,
    skip: true,
    correction_write: true,
    correction_skip: true,
  };
  var UUID_RE = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  var MAX_ANSWER_LENGTH = 250;

  var PASTE_BLOCKED_HINT = "Вставка в этом поле отключена — введите слово вручную.";
  var BLOCKED_BEFOREINPUT_TYPES = Object.create(null);
  BLOCKED_BEFOREINPUT_TYPES.insertFromPaste = true;
  BLOCKED_BEFOREINPUT_TYPES.insertFromPasteAsQuotation = true;
  BLOCKED_BEFOREINPUT_TYPES.insertFromDrop = true;

  var OFFLINE_SAVED_MESSAGE =
    "Нет сети. Ответ сохранён на этом устройстве и отправится, когда сеть вернётся.";
  var SYNCING_MESSAGE = "Сеть вернулась. Отправляем сохранённый ответ…";
  var RATE_LIMITED_MESSAGE =
    "Слишком много запросов подряд. Подождите немного и попробуйте снова.";
  var SESSION_EXPIRED_MESSAGE =
    "Сессия истекла. Войдите снова — ответ сохранён на этом устройстве.";
  var SUBMIT_ERROR_MESSAGE =
    "Не удалось отправить ответ. Обновите страницу и попробуйте снова.";

  var inFlightSync = null;
  var inFlightKeys = Object.create(null);
  var activeFormCtrl = null;

  function defaultStorage() {
    if (typeof window === "undefined") return null;
    try {
      return window.localStorage || null;
    } catch (_err) {
      return null;
    }
  }

  function defaultFetch() {
    if (typeof window === "undefined" || typeof window.fetch !== "function") {
      return null;
    }
    return function (input, init) {
      return window.fetch(input, init);
    };
  }

  function normalizeRoundNumber(roundNumber) {
    return typeof roundNumber === "number" && Number.isInteger(roundNumber) && roundNumber >= 0
      ? roundNumber
      : 0;
  }

  function isSkipStep(step) {
    return step === "skip" || step === "correction_skip";
  }

  function createUuid() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
      return crypto.randomUUID();
    }
    var bytes = new Uint8Array(16);
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      crypto.getRandomValues(bytes);
    } else {
      for (var i = 0; i < 16; i += 1) {
        bytes[i] = Math.floor(Math.random() * 256);
      }
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    var hex = [];
    for (var j = 0; j < 16; j += 1) {
      hex.push((bytes[j] + 0x100).toString(16).slice(1));
    }
    return (
      hex.slice(0, 4).join("") + "-" +
      hex.slice(4, 6).join("") + "-" +
      hex.slice(6, 8).join("") + "-" +
      hex.slice(8, 10).join("") + "-" +
      hex.slice(10, 16).join("")
    );
  }

  function assertNoAnswerKeys(value, seen) {
    if (value === null || typeof value !== "object") return;
    var visited = seen || [];
    if (visited.indexOf(value) !== -1) return;
    visited.push(value);

    if (Array.isArray(value)) {
      for (var i = 0; i < value.length; i += 1) {
        assertNoAnswerKeys(value[i], visited);
      }
      return;
    }

    var keys = Object.keys(value);
    for (var k = 0; k < keys.length; k += 1) {
      var key = keys[k];
      if (FORBIDDEN_KEY_SET[key.toLowerCase()]) {
        throw new Error('Offline drafts must never store answer key field "' + key + '"');
      }
      assertNoAnswerKeys(value[key], visited);
    }
  }

  function offlineDraftKey(ctx) {
    var round = normalizeRoundNumber(ctx.roundNumber);
    return OFFLINE_DRAFT_PREFIX + ctx.sessionKind + ":" + ctx.sessionId + ":" + round + ":" + ctx.question;
  }

  function typingDraftKey(ctx) {
    var round = normalizeRoundNumber(ctx.roundNumber);
    return TYPING_DRAFT_PREFIX + ctx.sessionKind + ":" + ctx.sessionId + ":" + round + ":" + ctx.question;
  }

  function draftEndpoint(draft) {
    var encoded = encodeURIComponent(draft.session_id);
    if (draft.session_kind === "check") {
      return "/assignments/" + encoded + "/check/";
    }
    if (draft.session_kind === "followup") {
      return "/assignments/" + encoded + "/followup/";
    }
    if (draft.session_kind === "review") {
      return "/review/" + encoded + "/";
    }
    return "";
  }

  function parseOfflineDraft(raw) {
    if (!raw || typeof raw !== "string") return null;
    var parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (_err) {
      return null;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    try {
      assertNoAnswerKeys(parsed);
    } catch (_err) {
      return null;
    }

    var eventId = typeof parsed.client_event_id === "string" ? parsed.client_event_id.trim() : "";
    if (
      eventId.length < 1 ||
      eventId.length > 120 ||
      typeof parsed.session_kind !== "string" ||
      !VALID_SESSION_KINDS[parsed.session_kind] ||
      typeof parsed.session_id !== "string" ||
      !UUID_RE.test(parsed.session_id) ||
      typeof parsed.round_number !== "number" ||
      !Number.isInteger(parsed.round_number) ||
      parsed.round_number < 0 ||
      typeof parsed.question !== "number" ||
      !Number.isInteger(parsed.question) ||
      parsed.question < 1 ||
      typeof parsed.step !== "string" ||
      !VALID_STEPS[parsed.step] ||
      typeof parsed.answer !== "string" ||
      typeof parsed.saved_at !== "string"
    ) {
      return null;
    }

    return {
      client_event_id: eventId,
      session_kind: parsed.session_kind,
      session_id: parsed.session_id,
      round_number: parsed.round_number,
      question: parsed.question,
      step: parsed.step,
      answer: parsed.answer.slice(0, MAX_ANSWER_LENGTH),
      saved_at: parsed.saved_at,
    };
  }

  function getOfflineDraft(ctx, storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return null;
    try {
      return parseOfflineDraft(storage.getItem(offlineDraftKey(ctx)));
    } catch (_err) {
      return null;
    }
  }

  function saveOfflineDraft(input, storageArg) {
    assertNoAnswerKeys(input);
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return null;
    var roundNumber = normalizeRoundNumber(input.round_number);
    var ctx = {
      sessionKind: input.session_kind,
      sessionId: input.session_id,
      roundNumber: roundNumber,
      question: input.question,
    };
    var existing = getOfflineDraft(ctx, storage);
    var requestedId = typeof input.client_event_id === "string" ? input.client_event_id.trim() : "";
    var clientEventId =
      (existing && existing.client_event_id) ||
      (requestedId.length >= 1 && requestedId.length <= 120 ? requestedId : createUuid());
    var draft = {
      client_event_id: clientEventId,
      session_kind: input.session_kind,
      session_id: input.session_id,
      round_number: roundNumber,
      question: input.question,
      step: input.step,
      answer: isSkipStep(input.step)
        ? ""
        : String(input.answer == null ? "" : input.answer).slice(0, MAX_ANSWER_LENGTH),
      saved_at: typeof input.saved_at === "string" ? input.saved_at : new Date().toISOString(),
    };
    assertNoAnswerKeys(draft);
    try {
      storage.setItem(offlineDraftKey(ctx), JSON.stringify(draft));
    } catch (_err) {
      return null;
    }
    return draft;
  }

  function removeOfflineDraft(ctx, storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return;
    try {
      storage.removeItem(offlineDraftKey(ctx));
    } catch (_err) {
      // Ignore storage errors cleanly.
    }
  }

  function listOfflineDrafts(storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return [];
    var entries = [];
    try {
      for (var i = 0; i < storage.length; i += 1) {
        var key = storage.key(i);
        if (!key || key.indexOf(OFFLINE_DRAFT_PREFIX) !== 0) continue;
        var draft = parseOfflineDraft(storage.getItem(key));
        if (draft) {
          entries.push({ key: key, draft: draft });
        }
      }
    } catch (_err) {
      return [];
    }
    entries.sort(function (a, b) {
      var timeCmp = a.draft.saved_at.localeCompare(b.draft.saved_at);
      return timeCmp !== 0 ? timeCmp : a.key.localeCompare(b.key);
    });
    var result = [];
    for (var j = 0; j < entries.length; j += 1) {
      result.push(entries[j].draft);
    }
    return result;
  }

  function getTypingDraft(ctx, storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return "";
    try {
      var value = storage.getItem(typingDraftKey(ctx));
      return typeof value === "string" ? value.slice(0, MAX_ANSWER_LENGTH) : "";
    } catch (_err) {
      return "";
    }
  }

  function saveTypingDraft(ctx, answer, storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return;
    try {
      var key = typingDraftKey(ctx);
      if (!answer || answer.length === 0) {
        storage.removeItem(key);
      } else {
        storage.setItem(key, String(answer).slice(0, MAX_ANSWER_LENGTH));
      }
    } catch (_err) {
      // Ignore storage errors cleanly.
    }
  }

  function removeTypingDraft(ctx, storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return;
    try {
      storage.removeItem(typingDraftKey(ctx));
    } catch (_err) {
      // Ignore storage errors cleanly.
    }
  }

  function clearAllLocalDrafts(storageArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    if (!storage) return;
    try {
      var keysToRemove = [];
      for (var i = 0; i < storage.length; i += 1) {
        var key = storage.key(i);
        if (
          key &&
          (key.indexOf(OFFLINE_DRAFT_PREFIX) === 0 || key.indexOf(TYPING_DRAFT_PREFIX) === 0)
        ) {
          keysToRemove.push(key);
        }
      }
      for (var j = 0; j < keysToRemove.length; j += 1) {
        storage.removeItem(keysToRemove[j]);
      }
    } catch (_err) {
      // Ignore storage errors cleanly.
    }
  }

  function getCsrfToken(form) {
    if (form) {
      var formInput = form.querySelector('input[name="csrfmiddlewaretoken"]');
      if (formInput && formInput.value) {
        return formInput.value;
      }
    }
    if (typeof document !== "undefined") {
      var anyInput = document.querySelector('input[name="csrfmiddlewaretoken"]');
      if (anyInput && anyInput.value) {
        return anyInput.value;
      }
      var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      if (match) {
        try {
          return decodeURIComponent(match[1]);
        } catch (_err) {
          return match[1];
        }
      }
    }
    return "";
  }

  function resolveFormEndpoint(form, draft) {
    if (form) {
      var action = form.getAttribute("action");
      if (action && action.indexOf("/") === 0 && action.indexOf("//") !== 0) {
        return action;
      }
    }
    return draftEndpoint(draft);
  }

  function buildFormBody(draft, csrfToken) {
    var body = new URLSearchParams();
    if (csrfToken) {
      body.set("csrfmiddlewaretoken", csrfToken);
    }
    if (draft.session_kind === "followup") {
      body.set("round_number", String(draft.round_number));
    }
    body.set("question", String(draft.question));
    body.set("step", draft.step);
    body.set("answer", isSkipStep(draft.step) ? "" : draft.answer);
    return body;
  }

  function classifyResponse(response) {
    if (!response) return { outcome: "server_error", url: "" };
    if (response.status === 401) return { outcome: "auth_expired", url: "" };
    if (response.status === 429) return { outcome: "rate_limited", url: "" };
    if (response.status === 403) return { outcome: "csrf_or_forbidden", url: "" };
    if (response.status === 400 || response.status === 404) return { outcome: "discard", url: "" };
    if (response.status >= 500) return { outcome: "server_error", url: "" };

    if (response.ok) {
      if (!response.url || typeof window === "undefined" || !window.location) {
        return { outcome: "ok", url: "" };
      }
      try {
        var parsed = new URL(response.url, window.location.origin);
        if (parsed.origin !== window.location.origin) {
          return { outcome: "server_error", url: "" };
        }
        if (parsed.pathname === "/login" || parsed.pathname === "/login/") {
          return { outcome: "auth_expired", url: "" };
        }
        if (parsed.searchParams.get("notice") === "rate_limited") {
          return { outcome: "rate_limited", url: "" };
        }
        return {
          outcome: "ok",
          url: parsed.pathname + parsed.search + parsed.hash,
        };
      } catch (_err) {
        return { outcome: "ok", url: "" };
      }
    }

    return { outcome: "server_error", url: "" };
  }

  function postDraft(draft, form, fetchImpl) {
    var endpoint = resolveFormEndpoint(form, draft);
    if (!endpoint) {
      return Promise.resolve({ outcome: "discard", url: "" });
    }
    var csrfToken = getCsrfToken(form);
    var headers = {};
    if (csrfToken) {
      headers["X-CSRFToken"] = csrfToken;
    }
    return fetchImpl(endpoint, {
      method: "POST",
      body: buildFormBody(draft, csrfToken),
      headers: headers,
      credentials: "same-origin",
    }).then(classifyResponse);
  }

  function runSyncOfflineDrafts(storage, fetchImpl) {
    var drafts = listOfflineDrafts(storage);
    var summary = {
      synced: 0,
      discarded: 0,
      failed: 0,
      shouldRefresh: false,
      syncedActive: false,
      syncedPaths: Object.create(null),
      authExpired: false,
      rateLimited: false,
      csrfError: false,
      offlineFailed: false,
      nextUrl: "",
    };

    var index = 0;

    function next() {
      if (index >= drafts.length) {
        return Promise.resolve(summary);
      }
      var draft = drafts[index];
      index += 1;

      var ctx = {
        sessionKind: draft.session_kind,
        sessionId: draft.session_id,
        roundNumber: draft.round_number,
        question: draft.question,
      };
      var key = offlineDraftKey(ctx);
      if (inFlightKeys[key]) {
        return next();
      }

      var matchesActive = Boolean(activeFormCtrl && activeFormCtrl.key === key);
      // A previous answer may still be queued if replacing it failed.
      if (matchesActive && activeFormCtrl.saveFailed) return next();
      var formForDraft = matchesActive ? activeFormCtrl.form : null;
      var endpointPath = resolveFormEndpoint(formForDraft, draft);

      inFlightKeys[key] = true;
      if (matchesActive) {
        activeFormCtrl.setControlsDisabled(true);
        activeFormCtrl.showStatus(SYNCING_MESSAGE, "info");
      }

      return postDraft(draft, formForDraft, fetchImpl)
        .then(function (classified) {
          delete inFlightKeys[key];

          if (classified.outcome === "ok") {
            removeOfflineDraft(ctx, storage);
            removeTypingDraft(ctx, storage);
            summary.synced += 1;
            summary.shouldRefresh = true;
            if (endpointPath) {
              summary.syncedPaths[endpointPath] = true;
            }
            if (matchesActive) {
              summary.syncedActive = true;
              activeFormCtrl.lock();
              if (classified.url) {
                summary.nextUrl = classified.url;
              }
            }
            return next();
          }

          if (classified.outcome === "discard") {
            removeOfflineDraft(ctx, storage);
            removeTypingDraft(ctx, storage);
            summary.discarded += 1;
            if (matchesActive) {
              activeFormCtrl.setControlsDisabled(false);
              activeFormCtrl.clearStatus();
            }
            return next();
          }

          summary.failed += 1;
          if (classified.outcome === "auth_expired") {
            summary.authExpired = true;
          } else if (classified.outcome === "rate_limited") {
            summary.rateLimited = true;
          } else if (classified.outcome === "csrf_or_forbidden") {
            summary.csrfError = true;
          } else {
            summary.offlineFailed = true;
          }
          return summary;
        })
        .catch(function () {
          delete inFlightKeys[key];
          summary.failed += 1;
          summary.offlineFailed = true;
          return summary;
        });
    }

    return next();
  }

  function syncOfflineDrafts(storageArg, fetchArg) {
    var storage = storageArg === undefined ? defaultStorage() : storageArg;
    var fetchImpl = fetchArg === undefined ? defaultFetch() : fetchArg;
    if (!storage || !fetchImpl) {
      return Promise.resolve({
        synced: 0,
        discarded: 0,
        failed: 0,
        shouldRefresh: false,
        syncedActive: false,
        syncedPaths: Object.create(null),
        authExpired: false,
        rateLimited: false,
        csrfError: false,
        offlineFailed: false,
        nextUrl: "",
      });
    }
    if (inFlightSync) {
      return inFlightSync;
    }
    inFlightSync = runSyncOfflineDrafts(storage, fetchImpl).finally(function () {
      inFlightSync = null;
    });
    return inFlightSync;
  }

  function syncNow() {
    if (typeof navigator !== "undefined" && navigator.onLine === false) {
      return;
    }
    if (listOfflineDrafts().length === 0) {
      return;
    }
    void syncOfflineDrafts().then(function (result) {
      if (activeFormCtrl && activeFormCtrl.saveFailed) return;
      if (result.shouldRefresh) {
        if (activeFormCtrl && result.syncedActive) {
          window.location.assign(result.nextUrl || window.location.pathname);
          return;
        }
        var currentPath = window.location.pathname;
        if (currentPath === "/" || Boolean(result.syncedPaths && result.syncedPaths[currentPath])) {
          window.location.reload();
          return;
        }
      }

      if (activeFormCtrl && !activeFormCtrl.isLocked()) {
        activeFormCtrl.setControlsDisabled(false);
        if (result.authExpired) {
          activeFormCtrl.showStatus(SESSION_EXPIRED_MESSAGE, "bad");
        } else if (result.rateLimited) {
          activeFormCtrl.showStatus(RATE_LIMITED_MESSAGE, "bad");
        } else if (result.csrfError) {
          activeFormCtrl.showStatus(SUBMIT_ERROR_MESSAGE, "bad");
        } else if (result.offlineFailed && getOfflineDraft(activeFormCtrl.ctx)) {
          activeFormCtrl.showStatus(OFFLINE_SAVED_MESSAGE, "near");
        }
      }
    });
  }

  function addDescribedBy(el, id) {
    if (!el || !id) return;
    var current = (el.getAttribute("aria-describedby") || "").trim();
    var ids = current ? current.split(/\s+/) : [];
    if (ids.indexOf(id) === -1) {
      ids.push(id);
      el.setAttribute("aria-describedby", ids.join(" "));
    }
  }

  function removeDescribedBy(el, id) {
    if (!el || !id) return;
    var current = (el.getAttribute("aria-describedby") || "").trim();
    if (!current) return;
    var ids = current.split(/\s+/).filter(function (token) {
      return token && token !== id;
    });
    if (ids.length > 0) {
      el.setAttribute("aria-describedby", ids.join(" "));
    } else {
      el.removeAttribute("aria-describedby");
    }
  }

  function bindAnswerGuard(input) {
    if (!input || input.getAttribute("data-answer-guard-bound") === "1") return;
    input.setAttribute("data-answer-guard-bound", "1");

    var hintId = input.getAttribute("data-answer-guard") || "";
    var hintEl =
      (hintId ? document.getElementById(hintId) : null) ||
      (input.form ? input.form.querySelector("[data-paste-hint]") : null);
    var pasteBlocked = false;

    function showPasteBlocked() {
      pasteBlocked = true;
      if (hintEl) {
        hintEl.textContent = PASTE_BLOCKED_HINT;
        hintEl.removeAttribute("hidden");
        if (hintEl.id) {
          addDescribedBy(input, hintEl.id);
        }
      }
    }

    function clearPasteBlocked() {
      pasteBlocked = false;
      if (hintEl) {
        hintEl.textContent = "";
        hintEl.setAttribute("hidden", "");
        if (hintEl.id) {
          removeDescribedBy(input, hintEl.id);
        }
      }
    }

    // Target-phase listeners: focus.js listens on document in capture phase,
    // so paste_attempt telemetry still fires before we preventDefault() here.
    input.addEventListener("paste", function (event) {
      event.preventDefault();
      showPasteBlocked();
    });

    input.addEventListener("drop", function (event) {
      event.preventDefault();
      showPasteBlocked();
    });

    input.addEventListener("beforeinput", function (event) {
      var inputType = event && typeof event.inputType === "string" ? event.inputType : "";
      if (BLOCKED_BEFOREINPUT_TYPES[inputType]) {
        event.preventDefault();
        showPasteBlocked();
      }
    });

    input.addEventListener("input", function () {
      if (pasteBlocked) {
        clearPasteBlocked();
      }
    });
  }

  function initAnswerGuard() {
    var inputs = document.querySelectorAll("input[data-answer-guard]");
    for (var i = 0; i < inputs.length; i += 1) {
      bindAnswerGuard(inputs[i]);
    }
  }

  function initWrittenForm() {
    var form = document.querySelector("form[data-draft-form]");
    if (!form) return;

    var sessionKind = form.getAttribute("data-draft-kind") || "";
    var sessionId = form.getAttribute("data-draft-session") || "";
    var roundNumber = parseInt(form.getAttribute("data-draft-round") || "0", 10);
    var question = parseInt(form.getAttribute("data-draft-question") || "", 10);
    var writeStep = form.getAttribute("data-draft-write-step") || "write";
    var skipStep = form.getAttribute("data-draft-skip-step") || "skip";

    if (
      !VALID_SESSION_KINDS[sessionKind] ||
      !UUID_RE.test(sessionId) ||
      !Number.isInteger(roundNumber) ||
      roundNumber < 0 ||
      !Number.isInteger(question) ||
      question < 1 ||
      !VALID_STEPS[writeStep] ||
      !VALID_STEPS[skipStep]
    ) {
      return;
    }

    var ctx = {
      sessionKind: sessionKind,
      sessionId: sessionId,
      roundNumber: roundNumber,
      question: question,
    };
    var slotKey = offlineDraftKey(ctx);
    var input = form.querySelector('input[name="answer"]');
    var statusEl = form.querySelector("[data-draft-status]");
    var buttons = form.querySelectorAll('button[type="submit"]');

    var submitting = false;
    var submittedLock = false;
    var statusTone = "";
    var lastClickedSubmitter = null;
    var clientEventId = createUuid();

    function showStatus(message, tone) {
      if (!statusEl) return;
      statusTone = tone || "info";
      var cls = "notice draft-status";
      if (tone === "near") {
        cls += " notice-near";
      } else if (tone === "bad") {
        cls += " notice-bad";
      }
      statusEl.className = cls;
      statusEl.textContent = message;
      statusEl.removeAttribute("hidden");
    }

    function clearStatus() {
      if (!statusEl) return;
      statusTone = "";
      statusEl.textContent = "";
      statusEl.className = "notice draft-status";
      statusEl.setAttribute("hidden", "");
    }

    function setControlsDisabled(disabled) {
      if (input) {
        input.disabled = disabled;
      }
      for (var i = 0; i < buttons.length; i += 1) {
        buttons[i].disabled = disabled;
      }
    }

    activeFormCtrl = {
      key: slotKey,
      saveFailed: false,
      ctx: ctx,
      form: form,
      showStatus: showStatus,
      clearStatus: clearStatus,
      setControlsDisabled: setControlsDisabled,
      lock: function () {
        submittedLock = true;
        setControlsDisabled(true);
      },
      unlock: function () {
        submitting = false;
        submittedLock = false;
        setControlsDisabled(false);
      },
      isLocked: function () {
        return submitting || submittedLock;
      },
    };

    var existingDraft = getOfflineDraft(ctx);
    if (existingDraft && (existingDraft.step === writeStep || existingDraft.step === skipStep)) {
      clientEventId = existingDraft.client_event_id;
      if (input) {
        input.value = isSkipStep(existingDraft.step) ? "" : existingDraft.answer;
      }
      showStatus(OFFLINE_SAVED_MESSAGE, "near");
    } else if (input && !input.value) {
      var savedTyping = getTypingDraft(ctx);
      if (savedTyping) {
        input.value = savedTyping;
      }
    }

    if (input) {
      input.addEventListener("input", function () {
        saveTypingDraft(ctx, input.value);
        if (statusTone === "bad" && !activeFormCtrl.saveFailed) {
          clearStatus();
        }
      });
    }

    for (var b = 0; b < buttons.length; b += 1) {
      buttons[b].addEventListener("click", function (event) {
        var target = event.currentTarget;
        lastClickedSubmitter = target;
        window.setTimeout(function () {
          if (lastClickedSubmitter === target) {
            lastClickedSubmitter = null;
          }
        }, 0);
      });
    }

    form.addEventListener("submit", function (event) {
      var isOffline = typeof navigator !== "undefined" && navigator.onLine === false;
      var fetchImpl = defaultFetch();
      if (!isOffline && !fetchImpl) {
        return;
      }

      event.preventDefault();
      if (submitting || submittedLock || inFlightKeys[slotKey]) {
        return;
      }

      var submitter = event.submitter || lastClickedSubmitter;
      lastClickedSubmitter = null;
      var submitterStep = submitter && submitter.name === "step" ? submitter.value : "";
      var step = submitterStep === writeStep || submitterStep === skipStep ? submitterStep : writeStep;
      var written = isSkipStep(step) ? "" : (input ? input.value : "");

      function persistLocally(message, tone) {
        var saved = saveOfflineDraft({
          client_event_id: clientEventId,
          session_kind: ctx.sessionKind,
          session_id: ctx.sessionId,
          round_number: ctx.roundNumber,
          question: ctx.question,
          step: step,
          answer: written,
        });
        activeFormCtrl.saveFailed = !saved;
        if (!saved) {
          showStatus("Не удалось сохранить ответ. Не закрывайте вкладку. Проверьте соединение и отправьте ответ ещё раз.", "bad");
          return;
        }
        clientEventId = saved.client_event_id;
        removeTypingDraft(ctx);
        showStatus(message || OFFLINE_SAVED_MESSAGE, tone || "near");
      }

      if (isOffline) {
        persistLocally(OFFLINE_SAVED_MESSAGE, "near");
        return;
      }

      var payload = {
        client_event_id: clientEventId,
        session_kind: ctx.sessionKind,
        session_id: ctx.sessionId,
        round_number: ctx.roundNumber,
        question: ctx.question,
        step: step,
        answer: isSkipStep(step) ? "" : written.slice(0, MAX_ANSWER_LENGTH),
        saved_at: new Date().toISOString(),
      };

      submitting = true;
      inFlightKeys[slotKey] = true;
      setControlsDisabled(true);
      clearStatus();

      postDraft(payload, form, fetchImpl)
        .then(function (classified) {
          delete inFlightKeys[slotKey];
          submitting = false;

          if (classified.outcome === "ok") {
            removeOfflineDraft(ctx);
            removeTypingDraft(ctx);
            submittedLock = true;
            window.location.assign(classified.url || window.location.pathname);
            return;
          }

          setControlsDisabled(false);

          if (classified.outcome === "rate_limited") {
            showStatus(RATE_LIMITED_MESSAGE, "bad");
            return;
          }
          if (classified.outcome === "auth_expired") {
            persistLocally(SESSION_EXPIRED_MESSAGE, "bad");
            return;
          }
          if (classified.outcome === "server_error") {
            persistLocally(OFFLINE_SAVED_MESSAGE, "near");
            return;
          }
          if (classified.outcome === "csrf_or_forbidden") {
            persistLocally(SUBMIT_ERROR_MESSAGE, "bad");
            return;
          }
          showStatus(SUBMIT_ERROR_MESSAGE, "bad");
        })
        .catch(function () {
          delete inFlightKeys[slotKey];
          submitting = false;
          setControlsDisabled(false);
          persistLocally(OFFLINE_SAVED_MESSAGE, "near");
        });
    });
  }

  function init() {
    if (window.__svDraftsInitialized) return;
    window.__svDraftsInitialized = true;

    initAnswerGuard();
    initWrittenForm();
    syncNow();

    window.addEventListener("online", syncNow);
    window.addEventListener("pageshow", function (event) {
      if (event.persisted && activeFormCtrl) {
        activeFormCtrl.unlock();
      }
      if (event.persisted) {
        syncNow();
      }
    });
  }

  window.SvOfflineDrafts = Object.freeze({
    OFFLINE_DRAFT_PREFIX: OFFLINE_DRAFT_PREFIX,
    TYPING_DRAFT_PREFIX: TYPING_DRAFT_PREFIX,
    FORBIDDEN_ANSWER_KEYS: Object.freeze(FORBIDDEN_ANSWER_KEYS.slice()),
    assertNoAnswerKeys: assertNoAnswerKeys,
    offlineDraftKey: offlineDraftKey,
    typingDraftKey: typingDraftKey,
    getOfflineDraft: getOfflineDraft,
    saveOfflineDraft: saveOfflineDraft,
    removeOfflineDraft: removeOfflineDraft,
    listOfflineDrafts: listOfflineDrafts,
    getTypingDraft: getTypingDraft,
    saveTypingDraft: saveTypingDraft,
    removeTypingDraft: removeTypingDraft,
    clearAllLocalDrafts: clearAllLocalDrafts,
    syncOfflineDrafts: syncOfflineDrafts,
  });

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
