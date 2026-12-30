(() => {
  "use strict";

  const PAGE_SIZE_STORAGE_KEY = "jatd-remote-page-size";
  const BROWSER_PREVIEW_STORAGE_KEY = "jatd-remote-browser-preview";

  const loginScreen = document.getElementById("login-screen");
  const loginError = document.getElementById("login-error");
  const loginLink = document.getElementById("login-link");
  const appRoot = document.getElementById("app-root");
  const logoutBtn = document.getElementById("logout-btn");
  const roleBadge = document.getElementById("role-badge");
  const accountAvatar = document.getElementById("account-avatar");
  const accountName = document.getElementById("account-name");

  const offlineBanner = document.getElementById("offline-banner");
  const offlineMessage = document.getElementById("offline-message");
  const offlineRefreshBtn = document.getElementById("offline-refresh-btn");

  const npName = document.getElementById("np-name");
  const npFill = document.getElementById("np-fill");
  const npPosition = document.getElementById("np-position");
  const npDuration = document.getElementById("np-duration");
  const btnPause = document.getElementById("btn-pause");
  const btnStop = document.getElementById("btn-stop");
  const btnLoop = document.getElementById("btn-loop");
  const btnLive = document.getElementById("btn-live");
  const adminMode = document.getElementById("admin-mode");
  const statusLine = document.getElementById("status-line");
  const searchInput = document.getElementById("search-input");
  const scopeToggle = document.getElementById("scope-toggle");
  const categoryInput = document.getElementById("category-input");
  const categoryChips = document.getElementById("category-chips");
  const categoryModeToggle = document.getElementById("category-mode-toggle");
  const clearFiltersBtn = document.getElementById("clear-filters-btn");
  const libraryList = document.getElementById("library-list");
  const librarySummary = document.getElementById("library-summary");
  const pageSizeSelect = document.getElementById("page-size-select");
  const pagePrevBtn = document.getElementById("page-prev");
  const pageNextBtn = document.getElementById("page-next");
  const pageIndicator = document.getElementById("page-indicator");
  const localAudio = document.getElementById("local-audio");
  const upNextPanel = document.getElementById("up-next-panel");
  const upNextList = document.getElementById("up-next-list");
  const liveQueuePanel = document.getElementById("live-queue-panel");
  const liveQueueList = document.getElementById("live-queue-list");
  const liveQueueClearBtn = document.getElementById("live-queue-clear-btn");
  const resumeQueueBtn = document.getElementById("resume-queue-btn");
  const myQueueSendBtn = document.getElementById("my-queue-send-btn");
  const myQueueClearBtn = document.getElementById("my-queue-clear-btn");
  const myQueueList = document.getElementById("my-queue-list");
  const myQueueEmpty = document.getElementById("my-queue-empty");

  // "admin", "poet" (Poet Laureate: can ride the host's Live mode) or "viewer" (read-only).
  // The server enforces the same rules; this only decides what to show and where Play goes.
  let currentRole = null;
  let currentUsername = "";
  let currentCacheId = "";
  let pageOffset = 0;
  let pageTotal = 0;
  let agentConnected = false;
  // Last offline explanation from a status payload; library responses don't carry one.
  let lastOfflineText = "";
  let localPreviewActive = false;
  let localPreviewBuffering = false;
  let lastHostIsLive = true;
  // Poet Laureate only: this browser is mirroring the host's Live mode.
  let guestLiveIntent = false;
  // Admin only: "Preview - Browser" is selected, so playback stays in this browser and the
  // jingle machine is left alone.
  let adminBrowserPreview = false;
  let lastHostLoopMode = "off";
  let localLoopMode = "off";
  let lastHostPlayState = "stopped";
  let currentLibraryItems = [];
  // The filter that produced currentLibraryItems (all pages, not just the visible one).
  let currentLibraryFilter = null;
  let localPreviewIndex = -1;
  // "library" = continuous local preview walks currentLibraryItems (existing behavior);
  // "queue" = it walks myQueue instead (session-only, resets on reload - Feature: remote queue).
  let localPreviewSource = "library";
  let myQueue = [];
  let statusSocket = null;
  let searchScope = "all";
  let categoryMode = "any";

  // Host playback position is only pushed every ~0.5s over the status socket;
  // interpolate between updates on every animation frame so the progress bar
  // moves smoothly instead of visibly stepping at each update.
  let hostPosition = 0;
  let hostDuration = 0;
  let hostPositionAtMs = 0;
  let hostPlaying = false;

  function renderPlaybackPosition() {
    let position = 0;
    let duration = 0;
    if (localPreviewActive) {
      position = localAudio.currentTime || 0;
      duration = localAudio.duration || 0;
    } else if (agentConnected) {
      duration = hostDuration;
      position = hostPosition;
      if (hostPlaying) {
        position += (performance.now() - hostPositionAtMs) / 1000;
      }
      if (duration > 0) {
        position = Math.max(0, Math.min(duration, position));
      }
    }
    const pct = duration > 0 ? Math.min(100, (position / duration) * 100) : 0;
    npFill.style.width = `${pct}%`;
    npPosition.textContent = formatSeconds(position);
    npDuration.textContent = formatSeconds(duration);
  }

  function playbackPositionAnimationLoop() {
    renderPlaybackPosition();
    requestAnimationFrame(playbackPositionAnimationLoop);
  }
  requestAnimationFrame(playbackPositionAnimationLoop);

  // -------------------------------------------------------------------------
  // Session / login
  // -------------------------------------------------------------------------

  function showLoginScreen() {
    loginScreen.classList.remove("hidden");
    appRoot.classList.add("hidden");
    if (statusSocket) {
      statusSocket.onclose = null;
      statusSocket.close();
      statusSocket = null;
    }
  }

  function showAppRoot() {
    loginScreen.classList.add("hidden");
    appRoot.classList.remove("hidden");
  }

  const ROLE_LABELS = { admin: "Admin", poet: "Poet Laureate", viewer: "Read Only" };

  function setAccount(session) {
    currentRole = session ? session.role : null;
    currentUsername = session ? session.username || "" : "";
    roleBadge.textContent = ROLE_LABELS[currentRole] || "";
    roleBadge.classList.toggle("hidden", !ROLE_LABELS[currentRole]);
    accountName.textContent = session ? session.display_name || currentUsername : "";
    accountAvatar.classList.toggle("hidden", !(session && session.avatar_url));
    if (session && session.avatar_url) {
      accountAvatar.src = session.avatar_url;
    }
    adminBrowserPreview =
      currentRole === "admin" && sessionStorage.getItem(BROWSER_PREVIEW_STORAGE_KEY) === "1";
    adminMode.classList.toggle("hidden", currentRole !== "admin");
    btnLive.classList.toggle("hidden", currentRole !== "poet");
  }

  // Why sign-in didn't finish: the server returns here with ?login=<reason>.
  const LOGIN_PROBLEMS = {
    denied: "Sign-in was cancelled on Discord.",
    retry: "Sign-in didn't finish in this browser (it may have opened in another app or browser). Please try again.",
    not_member: "That Discord account isn't a member of our Discord server.",
    failed: "Discord couldn't be reached. Please try again in a moment.",
    unavailable: "Signing in isn't set up on this server yet.",
  };

  function showLoginProblem() {
    const params = new URLSearchParams(window.location.search);
    const reason = params.get("login");
    if (!reason) return;
    loginError.textContent = LOGIN_PROBLEMS[reason] || LOGIN_PROBLEMS.failed;
    loginLink.classList.toggle("hidden", reason === "unavailable");
    // Drop the reason from the address bar, so a reload doesn't show it again.
    window.history.replaceState(null, "", window.location.pathname);
  }

  async function checkSession() {
    showLoginProblem();
    try {
      const response = await fetch("/api/session", { cache: "no-store" });
      const data = await response.json();
      if (data.authenticated) {
        setAccount(data);
        showAppRoot();
        initApp();
        return;
      }
    } catch (err) {
      loginError.textContent = "Could not reach the server.";
    }
    setAccount(null);
    showLoginScreen();
  }

  async function logout() {
    try {
      await fetch("/api/logout", { method: "POST" });
    } catch (err) {
      // ignore - we're logging out client-side regardless
    }
    if (localPreviewActive) {
      stopLocalPreview();
    }
    sessionStorage.removeItem(BROWSER_PREVIEW_STORAGE_KEY);
    setAccount(null);
    showLoginScreen();
  }

  logoutBtn.addEventListener("click", logout);

  // -------------------------------------------------------------------------
  // Offline / agent-connection state
  // -------------------------------------------------------------------------

  // Explains why the jingle machine is offline, from the reason it gave the server
  // (or "connection_lost" when it dropped without saying goodbye).
  function offlineTextForStatus(status) {
    const since = status.offline_since
      ? ` at ${new Date(status.offline_since * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`
      : "";
    switch (status.offline_reason) {
      case "shutdown":
        return `The jingle machine was shut down${since}.`;
      case "disconnect":
        return `The jingle machine disconnected from the server${since}.`;
      case "restart":
      case "connection_test":
        return "The jingle machine is reconnecting...";
      case "connection_lost":
        return `Lost connection to the jingle machine${since}. It will reconnect automatically if it is still running.`;
      default:
        return "";
    }
  }

  // offlineText: explanation to show while offline; omit to keep the last one.
  function setAgentConnected(connected, offlineText) {
    const changed = connected !== agentConnected;
    agentConnected = connected;
    if (offlineText !== undefined) {
      lastOfflineText = offlineText;
    }
    if (connected) {
      offlineBanner.classList.add("hidden");
    } else {
      lastHostIsLive = false;
      offlineMessage.textContent = lastOfflineText || "No jingle machine currently connected for control.";
      offlineBanner.classList.remove("hidden");
      if (changed && localPreviewActive) {
        stopLocalPreview();
      }
    }
    renderModeButton();
    updateControlsEnabled();
    if (changed) {
      fetchLibrary();
    }
  }

  function updateControlsEnabled() {
    // Pause/Stop act on the browser's own preview, or on the jingle machine when mirroring it.
    const canControl = isMirroringHost() || localPreviewActive;
    btnPause.disabled = !canControl;
    btnStop.disabled = !canControl;
    btnLoop.disabled = false;
    btnLive.disabled = !agentConnected;
    renderQueueSendButton();
    renderResumeButton();
  }

  offlineRefreshBtn.addEventListener("click", () => {
    refreshStatusOnce();
    fetchLibrary();
  });

  // -------------------------------------------------------------------------
  // Now-playing / status
  // -------------------------------------------------------------------------

  function formatSeconds(seconds) {
    const total = Math.max(0, Math.floor(seconds || 0));
    const minutes = Math.floor(total / 60);
    const secs = total % 60;
    return `${minutes}:${String(secs).padStart(2, "0")}`;
  }

  function showStatus(message, isError) {
    statusLine.textContent = message;
    statusLine.style.color = isError ? "#e57373" : "";
    if (message) {
      window.clearTimeout(showStatus._t);
      showStatus._t = window.setTimeout(() => {
        statusLine.textContent = "";
      }, 4000);
    }
  }

  async function callControl(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    if (response.status === 401) {
      showLoginScreen();
      return { ok: false, error: "Not signed in." };
    }
    let data = {};
    try {
      data = await response.json();
    } catch (err) {
      data = { ok: false, error: "Invalid response from server." };
    }
    if (response.status === 409) {
      showStatus("The jingle machine is not currently connected.", true);
      return data;
    }
    if (!data.ok) {
      showStatus(data.error || "Request failed.", true);
    }
    return data;
  }

  function renderQueuedJingles(queuedJingles) {
    const entries = Array.isArray(queuedJingles) ? queuedJingles : [];
    if (entries.length === 0) {
      upNextPanel.classList.add("hidden");
      upNextList.innerHTML = "";
      return;
    }
    upNextPanel.classList.remove("hidden");
    upNextList.innerHTML = "";
    entries.forEach((entry) => {
      const item = document.createElement("li");
      item.className = "up-next-item";
      const name = document.createElement("span");
      name.className = "up-next-name";
      name.textContent = `${entry.position + 1}. ${entry.name}`;
      item.appendChild(name);
      if (currentRole !== "viewer") {
        const cancelBtn = document.createElement("button");
        cancelBtn.className = "pager-btn up-next-cancel";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => cancelQueuedJingle(entry.queue_id));
        item.appendChild(cancelBtn);
      }
      upNextList.appendChild(item);
    });
  }

  async function cancelQueuedJingle(queueId) {
    const data = await callControl("/api/playback/cancel_queued", { queue_id: queueId });
    if (data.ok) {
      renderQueuedJingles(data.queued_jingles);
    }
  }

  // -------------------------------------------------------------------------
  // My Queue (session-only, per-browser reorderable queue) - Feature request
  // -------------------------------------------------------------------------

  function renderMyQueue() {
    const hasItems = myQueue.length > 0;
    myQueueSendBtn.disabled = !hasItems;
    myQueueClearBtn.disabled = !hasItems;
    myQueueEmpty.classList.toggle("hidden", hasItems);
    myQueueList.innerHTML = "";
    myQueue.forEach((item, index) => {
      const row = document.createElement("li");
      row.className = "up-next-item";
      const name = document.createElement("span");
      name.className = "up-next-name";
      name.textContent = `${index + 1}. ${item.name}`;
      const controls = document.createElement("div");
      controls.className = "my-queue-item-controls";

      const upBtn = document.createElement("button");
      upBtn.className = "pager-btn";
      upBtn.textContent = "\u2191";
      upBtn.disabled = index === 0;
      upBtn.addEventListener("click", () => moveMyQueueItem(index, -1));

      const downBtn = document.createElement("button");
      downBtn.className = "pager-btn";
      downBtn.textContent = "\u2193";
      downBtn.disabled = index === myQueue.length - 1;
      downBtn.addEventListener("click", () => moveMyQueueItem(index, 1));

      const removeBtn = document.createElement("button");
      removeBtn.className = "pager-btn";
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", () => removeFromMyQueue(index));

      controls.appendChild(upBtn);
      controls.appendChild(downBtn);
      controls.appendChild(removeBtn);
      row.appendChild(name);
      row.appendChild(controls);
      myQueueList.appendChild(row);
    });
  }

  function renderQueueSendButton() {
    myQueueSendBtn.textContent = isMirroringHost() ? "Send to Jingle Machine" : "Play Queue in Browser";
  }

  function addToMyQueue(item) {
    myQueue.push({ cache_id: item.cache_id, name: item.name });
    renderMyQueue();
    showStatus(`Added "${item.name}" to your queue.`);
  }

  function removeFromMyQueue(index) {
    if (index < 0 || index >= myQueue.length) return;
    myQueue.splice(index, 1);
    renderMyQueue();
  }

  function moveMyQueueItem(index, direction) {
    const targetIndex = index + direction;
    if (targetIndex < 0 || targetIndex >= myQueue.length) return;
    const [entry] = myQueue.splice(index, 1);
    myQueue.splice(targetIndex, 0, entry);
    renderMyQueue();
  }

  function clearMyQueue() {
    myQueue = [];
    renderMyQueue();
  }

  async function sendQueueToJingleMachine() {
    if (myQueue.length === 0) return;
    if (isMirroringHost()) {
      const body = {
        cache_id: myQueue[0].cache_id,
        loop_mode: "continuous",
        live: lastHostIsLive,
        queue: myQueue.map((entry) => entry.cache_id),
      };
      const data = await callControl("/api/playback/play", body);
      if (data.ok && data.queued) {
        showStatus("Your queue is queued - it'll start once the current jingle finishes.");
      }
      return;
    }
    // Offline (or not mirroring host): play the custom queue locally, same as an
    // individual jingle preview works today, advancing through myQueue in order.
    localLoopMode = "continuous";
    renderLoopButton();
    startLocalPreview(myQueue[0], "queue");
  }

  myQueueSendBtn.addEventListener("click", sendQueueToJingleMachine);
  myQueueClearBtn.addEventListener("click", clearMyQueue);
  renderMyQueue();

  // -------------------------------------------------------------------------
  // Live Queue (the desktop-visible remote queue currently playing/interrupted)
  // -------------------------------------------------------------------------

  let lastLiveQueueLength = -1;
  let lastLiveQueueSignature = "";

  function renderLiveQueue(activeRemoteQueue, liveQueueOwner, totalCount) {
    const entries = Array.isArray(activeRemoteQueue) ? activeRemoteQueue : [];
    // The host sends only the next ~100 items of a long queue, plus the full count.
    const total = Number.isFinite(totalCount) ? Math.max(totalCount, entries.length) : entries.length;
    // Only the user who started the live queue (or an admin) may clear it; the
    // server enforces the same rule.
    const canClear =
      currentRole === "admin" ||
      (currentRole === "poet" && Boolean(liveQueueOwner) && liveQueueOwner === currentUsername);
    liveQueueClearBtn.classList.toggle("hidden", !canClear);
    if (entries.length === 0) {
      liveQueuePanel.classList.add("hidden");
      liveQueueList.innerHTML = "";
      lastLiveQueueLength = -1;
      lastLiveQueueSignature = "";
      return;
    }
    if (lastLiveQueueLength >= 0 && total > lastLiveQueueLength) {
      showStatus("The desktop added a jingle to the live queue.");
    }
    lastLiveQueueLength = total;
    liveQueuePanel.classList.remove("hidden");
    // Status frames arrive several times a second; only rebuild the list when it changed.
    const signature = JSON.stringify([total, entries.map((entry) => [entry.name, Boolean(entry.current)])]);
    if (signature === lastLiveQueueSignature) {
      return;
    }
    lastLiveQueueSignature = signature;
    liveQueueList.innerHTML = "";
    entries.forEach((entry) => {
      const item = document.createElement("li");
      item.className = "up-next-item";
      const name = document.createElement("span");
      name.className = "up-next-name";
      name.textContent = entry.current ? `\u25b6 ${entry.name}` : entry.name;
      item.appendChild(name);
      liveQueueList.appendChild(item);
    });
    if (total > entries.length) {
      const more = document.createElement("li");
      more.className = "up-next-item live-queue-more";
      more.textContent = `…and ${total - entries.length} more`;
      liveQueueList.appendChild(more);
    }
  }

  liveQueueClearBtn.addEventListener("click", async () => {
    if (!window.confirm("Clear the live queue? The jingle playing now will finish, then playback stops.")) {
      return;
    }
    const data = await callControl("/api/playback/clear_live_queue", {});
    if (data.ok) {
      showStatus("Live queue cleared - the current jingle will finish, then playback stops.");
    }
  });

  let lastHasInterruptedQueue = false;

  function renderResumeButton() {
    // Resuming plays on the jingle machine, so only offer it while mirroring the host.
    resumeQueueBtn.classList.toggle("hidden", !(lastHasInterruptedQueue && isMirroringHost()));
  }

  resumeQueueBtn.addEventListener("click", async () => {
    const data = await callControl("/api/playback/resume_queue", {});
    if (data.ok && data.queued) {
      showStatus("Resume queued - it'll start once the current jingle finishes.");
    }
  });

  function applyStatus(status) {
    setAgentConnected(Boolean(status.agent_connected), offlineTextForStatus(status) || status.message || "");
    if (!agentConnected) {
      return;
    }
    renderQueuedJingles(status.queued_jingles);
    renderLiveQueue(status.active_remote_queue, status.live_queue_owner || "", status.active_remote_queue_total);
    lastHasInterruptedQueue = Boolean(status.has_interrupted_queue);
    const isLive = status.is_live_mode !== false;
    if (guestLiveIntent && !isLive) {
      // Host dropped out of Live while this browser was mirroring it - fall back to local preview
      // so further Plays go to the browser instead of the host's (now Preview) output device.
      guestLiveIntent = false;
      showStatus("Host switched to Preview - your session is back to local preview mode.", true);
    }
    lastHostIsLive = isLive;
    updateControlsEnabled();
    // Always track the host's real loop/play state, even while local preview owns the
    // Now Playing UI, so the controls are correct the moment this browser mirrors the host
    // again (and the loop button can flag a host/local mismatch).
    lastHostLoopMode = status.loop_mode || "off";
    lastHostPlayState = status.state || "stopped";

    if (localPreviewActive) {
      // Local preview owns the Now Playing UI - the host's real status is ignored until it ends/stops.
      renderModeButton();
      renderLoopButton();
      renderPlayButton();
      return;
    }
    currentCacheId = status.current_cache_id || "";
    npName.textContent = status.current_name || "Nothing playing";
    hostDuration = status.duration_seconds || 0;
    hostPosition = status.position_seconds || 0;
    hostPositionAtMs = performance.now();
    hostPlaying = (status.state || "stopped") === "playing";
    renderPlaybackPosition();

    renderLoopButton();
    renderModeButton();
    renderPlayButton();

    highlightPlayingRow();
  }

  // Whether Play/Pause/Stop/Loop in this browser act on the jingle machine. Otherwise they
  // only affect playback in this browser, and nothing is sent to the jingle machine.
  function isMirroringHost() {
    if (!agentConnected) return false;
    if (currentRole === "admin") return !adminBrowserPreview;
    return currentRole === "poet" && guestLiveIntent;
  }

  function loopModeLabel(mode) {
    return mode === "loop" ? "On" : mode === "continuous" ? "Continuous" : "Off";
  }

  function renderLoopButton() {
    const mirroring = isMirroringHost();
    const mode = mirroring ? lastHostLoopMode : localLoopMode;
    btnLoop.dataset.mode = mode;
    let text = `Loop: ${loopModeLabel(mode)}`;
    if (!mirroring && agentConnected && lastHostLoopMode !== mode) {
      // This browser is in local-preview mode, so the button controls local playback only -
      // but make it obvious when the jingle machine itself is in a different loop mode
      // (e.g. a queue this user started is still running in Continuous on the host).
      text += ` (Host: ${loopModeLabel(lastHostLoopMode)})`;
    }
    btnLoop.textContent = text;
  }

  function renderPlayButton() {
    if (localPreviewBuffering) {
      btnPause.textContent = "Loading\u2026";
      return;
    }
    let state;
    if (isMirroringHost()) {
      state = lastHostPlayState;
    } else if (localPreviewActive) {
      state = localAudio.paused ? "paused" : "playing";
    } else {
      state = "stopped";
    }
    btnPause.textContent = state === "playing" ? "Pause" : state === "paused" ? "Resume" : "Play Selected";
  }

  function renderModeButton() {
    if (currentRole === "admin") {
      // With no jingle machine connected, playback can only happen in this browser.
      const mode = !isMirroringHost() ? "browser" : lastHostIsLive ? "live" : "preview";
      adminMode.querySelectorAll(".admin-mode-btn").forEach((btn) => {
        const active = btn.dataset.mode === mode;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
        btn.disabled = !agentConnected;
      });
      return;
    }
    btnLive.dataset.live = String(guestLiveIntent);
    btnLive.textContent = guestLiveIntent ? "Mode: Live" : "Mode: Preview";
  }

  function highlightPlayingRow() {
    document.querySelectorAll(".library-item").forEach((el) => {
      el.classList.toggle("playing", el.dataset.cacheId === currentCacheId);
    });
  }

  // The server pushes a status frame every 0.5s. Phones that sleep or background the tab
  // can leave the socket "open" but dead without ever firing onclose, so the UI silently
  // shows stale host state (e.g. the wrong loop mode). Track frame arrival and force a
  // reconnect when the stream goes quiet or the page becomes visible again.
  const STATUS_STALE_MS = 5000;
  let lastStatusFrameAt = 0;

  function restartStatusSocket() {
    if (statusSocket) {
      statusSocket.onclose = null;
      statusSocket.onerror = null;
      try {
        statusSocket.close();
      } catch (err) {
        // already closed
      }
      statusSocket = null;
    }
    connectWebSocket();
  }

  function statusStreamIsStale() {
    return statusSocket !== null && performance.now() - lastStatusFrameAt > STATUS_STALE_MS;
  }

  window.setInterval(() => {
    if (document.visibilityState === "visible" && statusStreamIsStale()) {
      restartStatusSocket();
    }
  }, 2000);

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || statusSocket === null) {
      return;
    }
    // Fetch fresh status right away rather than waiting on the socket.
    refreshStatusOnce();
    if (statusStreamIsStale()) {
      restartStatusSocket();
    }
  });

  function connectWebSocket() {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${protocol}//${window.location.host}/ws/status`);
    statusSocket = ws;
    // Give the new connection a full stale window before the watchdog judges it.
    lastStatusFrameAt = performance.now();
    ws.onmessage = (event) => {
      lastStatusFrameAt = performance.now();
      try {
        applyStatus(JSON.parse(event.data));
      } catch (err) {
        // ignore malformed frames
      }
    };
    ws.onclose = () => {
      if (statusSocket === ws) {
        window.setTimeout(() => {
          // Skip if the watchdog/visibility handler (or logout) already replaced it.
          if (statusSocket === ws) {
            connectWebSocket();
          }
        }, 2000);
      }
    };
    ws.onerror = () => ws.close();
  }

  async function refreshStatusOnce() {
    try {
      const response = await fetch("/api/status");
      if (response.status === 401) {
        showLoginScreen();
        return;
      }
      applyStatus(await response.json());
    } catch (err) {
      // handled by websocket retry
    }
  }

  // -------------------------------------------------------------------------
  // Playback (live/admin control + guest local preview)
  // -------------------------------------------------------------------------

  function triggerPlay(item) {
    if (!item.cache_id) {
      showStatus("This jingle isn't available for preview.", true);
      return;
    }
    // Only mirror the real host's Live/Preview output when a jingle machine is actually
    // connected; otherwise (offline, or not mirroring the host) always fall back to
    // browser-local preview - which works from the jingleserver cache even with no agent.
    if (isMirroringHost()) {
      const loopMode = btnLoop.dataset.mode || "off";
      const body = {
        cache_id: item.cache_id,
        loop_mode: loopMode,
        live: lastHostIsLive,
      };
      if (loopMode === "continuous") {
        // Continuous playback must advance through *this* browser's current
        // filtered/sorted view, not whatever the desktop app's table happens
        // to show - send it explicitly so the host can build the right queue.
        body.queue = currentLibraryItems.map((entry) => entry.cache_id);
        // The visible page is capped by the page size; also send the filter so the
        // host can queue every matching jingle across all pages, in the same order.
        if (currentLibraryFilter) {
          body.library_filter = currentLibraryFilter;
        }
      }
      callControl("/api/playback/play", body).then((data) => {
        if (data.ok && data.queued) {
          showStatus(`${item.name} is queued - it'll play once the current jingle finishes.`);
        }
      });
      return;
    }
    startLocalPreview(item, "library");
  }

  function currentPreviewSourceItems() {
    return localPreviewSource === "queue" ? myQueue : currentLibraryItems;
  }

  function startLocalPreview(item, source) {
    // The <audio> element fetches directly from /api/audio so the browser can progressively
    // buffer/stream large jingles instead of waiting for a full blob download before playback.
    // This works whether the jingle machine is connected (live relay) or not (served from
    // jingleserver's offline cache), as long as the jingle has been cached at least once.
    const audioUrl = `/api/audio/${encodeURIComponent(item.cache_id)}`;
    localPreviewBuffering = true;
    localAudio.src = audioUrl;
    localAudio.loop = localLoopMode === "loop";
    localPreviewActive = true;
    localPreviewSource = source || "library";
    localPreviewIndex = currentPreviewSourceItems().findIndex((entry) => entry.cache_id === item.cache_id);
    currentCacheId = item.cache_id;
    npName.textContent = `${item.name} (buffering\u2026)`;
    npName.classList.add("buffering");
    highlightPlayingRow();
    updateControlsEnabled();
    renderPlayButton();
    localAudio.play().catch((error) => {
      localPreviewBuffering = false;
      localPreviewActive = false;
      npName.classList.remove("buffering");
      updateControlsEnabled();
      renderPlayButton();
      if (error.name === "NotAllowedError") {
        showStatus("Browser playback was blocked. Tap Play again.", true);
      } else {
        showStatus("Preview could not start. The audio file may be unavailable or unsupported.", true);
      }
    });
  }

  function stopLocalPreview() {
    localAudio.pause();
    localAudio.removeAttribute("src");
    localAudio.load();
    localPreviewActive = false;
    localPreviewBuffering = false;
    localPreviewIndex = -1;
    localPreviewSource = "library";
    npName.classList.remove("buffering");
    updateControlsEnabled();
    refreshStatusOnce();
  }

  // Position/duration display for local preview is driven continuously by
  // the playbackPositionAnimationLoop rAF loop; timeupdate isn't needed for that.
  localAudio.addEventListener("ended", () => {
    if (!localPreviewActive) return;
    const sourceItems = currentPreviewSourceItems();
    if (localLoopMode === "continuous" && localPreviewIndex >= 0 && localPreviewIndex + 1 < sourceItems.length) {
      startLocalPreview(sourceItems[localPreviewIndex + 1], localPreviewSource);
      return;
    }
    stopLocalPreview();
  });

  localAudio.addEventListener("play", renderPlayButton);
  localAudio.addEventListener("pause", renderPlayButton);

  // Fired whenever playback stalls waiting on more chunks to arrive (initial
  // load or mid-playback rebuffer on a slow connection) - show a graceful
  // loading state instead of an error, and clear it once enough data is buffered.
  localAudio.addEventListener("waiting", () => {
    if (!localPreviewActive) return;
    localPreviewBuffering = true;
    npName.classList.add("buffering");
    renderPlayButton();
  });

  localAudio.addEventListener("playing", () => {
    if (!localPreviewActive) return;
    localPreviewBuffering = false;
    npName.classList.remove("buffering");
    const item = currentPreviewSourceItems().find((entry) => entry.cache_id === currentCacheId);
    npName.textContent = item ? `${item.name} (local preview)` : "Local preview";
    renderPlayButton();
  });

  localAudio.addEventListener("error", () => {
    if (!localPreviewActive) return;
    localPreviewBuffering = false;
    npName.classList.remove("buffering");
    localPreviewActive = false;
    updateControlsEnabled();
    renderPlayButton();
    showStatus("Preview playback failed (connection issue) - try again.", true);
  });

  // -------------------------------------------------------------------------
  // Library
  // -------------------------------------------------------------------------

  function renderLibrary(items) {
    currentLibraryItems = items;
    libraryList.innerHTML = "";
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "library-item";
      row.dataset.cacheId = item.cache_id || "";
      row.title = item.cache_id ? "Double-click to play" : "";

      const info = document.createElement("div");
      info.className = "info";
      const name = document.createElement("div");
      name.className = "name";
      name.textContent = item.name;
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = formatSeconds(item.duration_seconds);
      info.appendChild(name);
      info.appendChild(meta);
      if (item.categories && item.categories.length) {
        const badges = document.createElement("div");
        badges.className = "tag-badges";
        for (const category of item.categories) {
          const badge = document.createElement("span");
          badge.className = "tag-badge";
          badge.textContent = category;
          badges.appendChild(badge);
        }
        info.appendChild(badges);
      }
      row.appendChild(info);

      if (item.cache_id) {
        const playBtn = document.createElement("button");
        playBtn.textContent = "Play";
        playBtn.addEventListener("click", () => triggerPlay(item));
        row.appendChild(playBtn);

        const queueBtn = document.createElement("button");
        queueBtn.textContent = "+ Queue";
        queueBtn.addEventListener("click", () => addToMyQueue(item));
        row.appendChild(queueBtn);

        // Desktop convenience: double-click anywhere in the row plays it (mobile keeps the explicit Play tap target).
        row.addEventListener("dblclick", (event) => {
          if (event.target.closest("button")) {
            return;
          }
          triggerPlay(item);
        });
      }

      libraryList.appendChild(row);
    }
    highlightPlayingRow();
  }

  function currentPageSize() {
    return parseInt(pageSizeSelect.value, 10) || 0;
  }

  function updatePagerControls() {
    const limit = currentPageSize();
    const totalPages = limit > 0 ? Math.max(1, Math.ceil(pageTotal / limit)) : 1;
    const currentPage = limit > 0 ? Math.floor(pageOffset / limit) + 1 : 1;
    pageIndicator.textContent = `Page ${currentPage} of ${totalPages}`;
    pagePrevBtn.disabled = pageOffset <= 0;
    pageNextBtn.disabled = limit <= 0 || pageOffset + limit >= pageTotal;
  }

  let searchDebounce = null;

  // Lowercase and keep only letters/digits, so "Can't" and "cant" compare equal.
  function normalizeSearchText(text) {
    return String(text).toLocaleLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  }

  function searchMatches(query, fields) {
    const normalizedQuery = normalizeSearchText(query);
    if (!normalizedQuery) {
      const plainQuery = query.trim().toLocaleLowerCase();
      return fields.some((field) => String(field).toLocaleLowerCase().includes(plainQuery));
    }
    return fields.some((field) => normalizeSearchText(field).includes(normalizedQuery));
  }

  function filterOfflineLibrary(items, query, scope, categories, mode, limit, offset) {
    const search = query.trim();
    const wantedCategories = categories.map((entry) => entry.toLocaleLowerCase()).filter(Boolean);
    const matches = items.filter((item) => {
      const itemCategories = (item.categories || []).map((entry) => String(entry).toLocaleLowerCase());
      if (wantedCategories.length) {
        const matchesAll = wantedCategories.every((category) => itemCategories.includes(category));
        const matchesAny = wantedCategories.some((category) => itemCategories.includes(category));
        if (mode === "all" ? !matchesAll : !matchesAny) {
          return false;
        }
      }
      if (search) {
        const fields =
          scope === "name"
            ? [item.name || ""]
            : scope === "tag"
            ? item.categories || []
            : [item.name || "", ...(item.categories || [])];
        if (!searchMatches(search, fields)) {
          return false;
        }
      }
      return true;
    });
    return {
      items: limit > 0 ? matches.slice(offset, offset + limit) : matches.slice(offset),
      total: matches.length,
    };
  }

  async function fetchLibrary() {
    const searchText = searchInput.value.trim();
    const categories = parseCategoryInput();
    const search = encodeURIComponent(searchText);
    const category = encodeURIComponent(categories.join(","));
    const limit = currentPageSize();
    try {
      const response = await fetch(
        `/api/library?search=${search}&scope=${searchScope}&category=${category}&category_mode=${categoryMode}&limit=${limit}&offset=${pageOffset}`
      );
      if (response.status === 401) {
        showLoginScreen();
        return;
      }
      const data = await response.json();
      setAgentConnected(Boolean(data.agent_connected));
      let items = data.items || [];
      pageTotal = data.total || items.length;
      if (!data.agent_connected && (searchText || categories.length) && !data.offline_filter_applied) {
        const fallback = filterOfflineLibrary(items, searchText, searchScope, categories, categoryMode, limit, pageOffset);
        items = fallback.items;
        pageTotal = fallback.total;
      }
      currentLibraryFilter = {
        search: searchText,
        scope: searchScope,
        category: categories.join(","),
        category_mode: categoryMode,
      };
      renderLibrary(items);
      const shown = items.length;
      if (agentConnected) {
        librarySummary.textContent = `Showing ${shown} of ${pageTotal} jingles`;
      } else if (shown === 0) {
        librarySummary.textContent = data.message || "No jingle machine currently connected, and no cached library is available.";
      } else {
        librarySummary.textContent = `Showing ${shown} cached jingle(s) - jingle machine offline.`;
      }
      updatePagerControls();
    } catch (err) {
      librarySummary.textContent = "Could not load library.";
    }
  }

  searchInput.addEventListener("input", () => {
    updateClearButtonState();
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(() => {
      pageOffset = 0;
      fetchLibrary();
    }, 250);
  });

  scopeToggle.addEventListener("click", (event) => {
    const btn = event.target.closest(".segmented-btn");
    if (!btn) return;
    searchScope = btn.dataset.scope;
    scopeToggle.querySelectorAll(".segmented-btn").forEach((entry) => entry.classList.toggle("active", entry === btn));
    pageOffset = 0;
    fetchLibrary();
  });

  categoryModeToggle.addEventListener("click", (event) => {
    const btn = event.target.closest(".segmented-btn");
    if (!btn) return;
    categoryMode = btn.dataset.mode;
    categoryModeToggle.querySelectorAll(".segmented-btn").forEach((entry) => entry.classList.toggle("active", entry === btn));
    pageOffset = 0;
    fetchLibrary();
  });

  // The category textbox is the single source of truth (comma-separated, like the desktop app) - chips are just a live preview of it.
  function parseCategoryInput() {
    return categoryInput.value
      .split(",")
      .map((entry) => entry.trim())
      .filter(Boolean);
  }

  function updateClearButtonState() {
    clearFiltersBtn.disabled = !searchInput.value.trim() && !categoryInput.value.trim();
  }

  function renderCategoryChips() {
    const categories = parseCategoryInput();
    categoryChips.innerHTML = "";
    for (const category of categories) {
      const chip = document.createElement("span");
      chip.className = "chip";
      const label = document.createElement("span");
      label.textContent = category;
      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "chip-remove";
      removeBtn.textContent = "\u00d7";
      removeBtn.setAttribute("aria-label", `Remove ${category} filter`);
      removeBtn.addEventListener("click", () => {
        const remaining = parseCategoryInput().filter((entry) => entry.toLocaleLowerCase() !== category.toLocaleLowerCase());
        categoryInput.value = remaining.join(", ");
        renderCategoryChips();
        updateClearButtonState();
        pageOffset = 0;
        fetchLibrary();
      });
      chip.appendChild(label);
      chip.appendChild(removeBtn);
      categoryChips.appendChild(chip);
    }
  }

  let categoryDebounce = null;
  categoryInput.addEventListener("input", () => {
    renderCategoryChips();
    updateClearButtonState();
    window.clearTimeout(categoryDebounce);
    categoryDebounce = window.setTimeout(() => {
      pageOffset = 0;
      fetchLibrary();
    }, 250);
  });

  clearFiltersBtn.addEventListener("click", () => {
    searchInput.value = "";
    categoryInput.value = "";
    renderCategoryChips();
    updateClearButtonState();
    pageOffset = 0;
    fetchLibrary();
  });

  pageSizeSelect.addEventListener("change", () => {
    localStorage.setItem(PAGE_SIZE_STORAGE_KEY, pageSizeSelect.value);
    pageOffset = 0;
    fetchLibrary();
  });

  pagePrevBtn.addEventListener("click", () => {
    const limit = currentPageSize();
    if (limit <= 0) return;
    pageOffset = Math.max(0, pageOffset - limit);
    fetchLibrary();
  });

  pageNextBtn.addEventListener("click", () => {
    const limit = currentPageSize();
    if (limit <= 0) return;
    if (pageOffset + limit >= pageTotal) return;
    pageOffset += limit;
    fetchLibrary();
  });

  // -------------------------------------------------------------------------
  // Now-playing controls
  // -------------------------------------------------------------------------

  btnPause.addEventListener("click", () => {
    if (localPreviewActive) {
      if (localAudio.paused) {
        localAudio.play();
      } else {
        localAudio.pause();
      }
      return;
    }
    if (!isMirroringHost()) return;
    callControl("/api/playback/pause");
  });
  btnStop.addEventListener("click", () => {
    if (localPreviewActive) {
      stopLocalPreview();
      return;
    }
    if (!isMirroringHost()) return;
    callControl("/api/playback/stop");
  });

  btnLoop.addEventListener("click", () => {
    const order = ["off", "loop", "continuous"];
    const next = order[(order.indexOf(btnLoop.dataset.mode || "off") + 1) % order.length];
    if (!isMirroringHost()) {
      // Not mirroring the host (offline, read-only, or previewing in the browser) - loop mode is purely local state.
      localLoopMode = next;
      renderLoopButton();
      if (localPreviewActive) {
        localAudio.loop = next === "loop";
      }
      return;
    }
    callControl("/api/playback/mode", { loop_mode: next });
  });

  function renderAfterModeChange() {
    renderModeButton();
    renderLoopButton();
    renderPlayButton();
    updateControlsEnabled();
  }

  // Poet Laureate: follow the host's Live mode, or go back to previewing in this browser.
  btnLive.addEventListener("click", async () => {
    if (!agentConnected) return;
    const nextLive = !guestLiveIntent;
    const data = await callControl("/api/playback/output", { live: nextLive });
    if (!data.ok) {
      return;
    }
    guestLiveIntent = nextLive;
    if (guestLiveIntent && localPreviewActive) {
      // Switched to mirroring the host - the local browser-only preview must stop.
      stopLocalPreview();
    }
    renderAfterModeChange();
  });

  function setAdminBrowserPreview(enabled) {
    adminBrowserPreview = enabled;
    // Remembered across reloads of this tab, so a refresh can't quietly send the next Play
    // to the jingle machine.
    if (enabled) {
      sessionStorage.setItem(BROWSER_PREVIEW_STORAGE_KEY, "1");
    } else {
      sessionStorage.removeItem(BROWSER_PREVIEW_STORAGE_KEY);
    }
  }

  adminMode.addEventListener("click", async (event) => {
    const btn = event.target.closest(".admin-mode-btn");
    if (!btn || !agentConnected) return;
    if (btn.dataset.mode === "browser") {
      // Purely local: the jingle machine keeps its current mode and whatever it's playing.
      setAdminBrowserPreview(true);
      renderAfterModeChange();
      return;
    }
    const nextLive = btn.dataset.mode === "live";
    const data = await callControl("/api/playback/output", { live: nextLive });
    if (!data.ok) {
      return;
    }
    lastHostIsLive = nextLive;
    setAdminBrowserPreview(false);
    if (localPreviewActive) {
      stopLocalPreview();
    }
    renderAfterModeChange();
  });

  // -------------------------------------------------------------------------
  // App init (called once per successful login/session check)
  // -------------------------------------------------------------------------

  function initApp() {
    const storedPageSize = localStorage.getItem(PAGE_SIZE_STORAGE_KEY);
    if (storedPageSize && pageSizeSelect.querySelector(`option[value="${storedPageSize}"]`)) {
      pageSizeSelect.value = storedPageSize;
    }
    updateControlsEnabled();
    refreshStatusOnce();
    connectWebSocket();
    fetchLibrary();
    renderModeButton();
    renderLoopButton();
    renderPlayButton();
  }

  checkSession();
})();
