(() => {
  if (!document.documentElement.dataset.platform && /Linux/i.test(navigator.platform || navigator.userAgent || "")) {
    document.documentElement.dataset.platform = "linux";
  }
  document.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    if (!window.webkit?.messageHandlers?.ygrDrag) return;
    const t = e.target;
    if (t && t.closest && t.closest("button, a, input, select, textarea, label, [role='button'], [contenteditable='true'], .log-out, .chat-feed, .crash-list, .nav-btn, pre, code")) return;
    try {
      window.webkit.messageHandlers.ygrDrag.postMessage(1);
    } catch (_) {}
  });
  const TOKEN = window.__YIGITZ_TOKEN__ || "";
  let activeTab = "main";
  let runningCmd = "";
  let wsStatus = null;
  let devStatus = null;
  let logLines = [];
  let liveLine = null;
  let showErrors = false;
  let activeRunId = 0;
  let consoleFollow = true;
  let consoleScrollRaf = 0;
  let lastConsoleScrollTop = 0;
  let lastAutoScrollAt = 0;
  let chatItems = [];
  let lastChatSig = "";
  let msgPollTimer = null;
  let crashLogs = [];
  let crashFilter = "all";
  let crashSearch = "";
  let crashLoadedForConn = false;
  let crashLoading = false;
  let sentCrashPaths = new Set();
  let manualDfuTimer = null;
  let scriptWaitingDfu = false;
  let scriptInDfuCountdown = false;
  let ios26BetaDismissed = false;
  let topicFiles = [];
  let topicListData = [];
  let selectedTarget = "auto";
  let lastDetectedTarget = "";
  let pendingImage = null;
  let pendingLog = null;
  let lastNotifiedDevKey = "";
  try {
    lastNotifiedDevKey = localStorage.getItem("yg_last_notified_dev_msg") || "";
  } catch {}
  let devNotifySeeded = Boolean(lastNotifiedDevKey);
  let logExpanded = false;
  try { selectedTarget = localStorage.getItem("yigitz_gui_target") || "auto"; } catch {}

  const KNOWN_TARGETS = new Set(["n71_ios16", "n66_ios16", "d111_ios18", "d101_ios18", "d11_ios18", "d10_ios18", "d111_ios26", "d101_ios26", "d11_ios26", "d10_ios26"]);
  let lastDevPollSeq = -1;
  let devicePollInFlight = false;
  let statusPollInFlight = false;

  const effectiveTarget = () => {
    if (KNOWN_TARGETS.has(selectedTarget)) return selectedTarget;
    if (devStatus && devStatus.connected && KNOWN_TARGETS.has(devStatus.target_id)) {
      lastDetectedTarget = devStatus.target_id;
      return devStatus.target_id;
    }
    if (KNOWN_TARGETS.has(lastDetectedTarget)) {
      return lastDetectedTarget;
    }
    if (wsStatus && wsStatus.prepare_ready_a9_n66 && !wsStatus.prepare_ready_a9 && !wsStatus.prepare_ready_a10 && !wsStatus.prepare_ready_a10_d101 && !wsStatus.prepare_ready_a10_d11 && !wsStatus.prepare_ready_a10_d10) {
      return "n66_ios16";
    }
    if (wsStatus && wsStatus.prepare_ready_a10 && !wsStatus.prepare_ready_a9) {
      return "d111_ios18";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d101 && !wsStatus.prepare_ready_a9) {
      return "d101_ios18";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d11 && !wsStatus.prepare_ready_a9) {
      return "d11_ios18";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d10 && !wsStatus.prepare_ready_a9) {
      return "d10_ios18";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d111_ios26 && !wsStatus.prepare_ready_a9) {
      return "d111_ios26";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d101_ios26 && !wsStatus.prepare_ready_a9) {
      return "d101_ios26";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d11_ios26 && !wsStatus.prepare_ready_a9) {
      return "d11_ios26";
    }
    if (wsStatus && wsStatus.prepare_ready_a10_d10_ios26 && !wsStatus.prepare_ready_a9) {
      return "d10_ios26";
    }
    return "n71_ios16";
  };

  const isA10Target = () => {
    const t = effectiveTarget();
    return t === "d111_ios18" || t === "d101_ios18" || t === "d11_ios18" || t === "d10_ios18"
      || t === "d111_ios26" || t === "d101_ios26" || t === "d11_ios26" || t === "d10_ios26";
  };
  const isIos26Target = (tgt) => {
    const t = tgt || effectiveTarget();
    return t === "d111_ios26" || t === "d101_ios26" || t === "d11_ios26" || t === "d10_ios26";
  };
  const upgradeTarget26 = () => {
    const t = effectiveTarget();
    if (t === "d111_ios18" || t === "d111_ios26") return "d111_ios26";
    if (t === "d101_ios18" || t === "d101_ios26") return "d101_ios26";
    if (t === "d11_ios18" || t === "d11_ios26") return "d11_ios26";
    if (t === "d10_ios18" || t === "d10_ios26") return "d10_ios26";
    return "d111_ios26";
  };
  const ios26PrepReadyForBoard = () => {
    if (!wsStatus) return false;
    const t26 = upgradeTarget26();
    if (t26 === "d111_ios26") return Boolean(wsStatus.prepare_ready_a10_d111_ios26);
    if (t26 === "d101_ios26") return Boolean(wsStatus.prepare_ready_a10_d101_ios26);
    if (t26 === "d11_ios26") return Boolean(wsStatus.prepare_ready_a10_d11_ios26);
    if (t26 === "d10_ios26") return Boolean(wsStatus.prepare_ready_a10_d10_ios26);
    return false;
  };
  const ios26InstalledForBoard = () => {
    if (!wsStatus) return false;
    const t26 = upgradeTarget26();
    if (t26 === "d111_ios26") return Boolean(wsStatus.has_a10_bundle_d111_ios26);
    if (t26 === "d101_ios26") return Boolean(wsStatus.has_a10_bundle_d101_ios26);
    if (t26 === "d11_ios26") return Boolean(wsStatus.has_a10_bundle_d11_ios26);
    if (t26 === "d10_ios26") return Boolean(wsStatus.has_a10_bundle_d10_ios26);
    return false;
  };
  const ios18InstalledForBoard = () => {
    if (!wsStatus) return false;
    const t26 = upgradeTarget26();
    if (t26 === "d111_ios26") return Boolean(wsStatus.has_a10_bundle_d111);
    if (t26 === "d101_ios26") return Boolean(wsStatus.has_a10_bundle_d101);
    if (t26 === "d11_ios26") return Boolean(wsStatus.has_a10_bundle_d11);
    if (t26 === "d10_ios26") return Boolean(wsStatus.has_a10_bundle_d10);
    return false;
  };
  const isN66Target = () => effectiveTarget() === "n66_ios16";
  const isD101Target = () => {
    const t = effectiveTarget();
    return t === "d101_ios18" || t === "d101_ios26";
  };
  const isQualcommA10Target = () => {
    const t = effectiveTarget();
    return t === "d11_ios18" || t === "d10_ios18" || t === "d11_ios26" || t === "d10_ios26";
  };
  const secBtnLabel = () => (isA10Target() ? "VOLUME DOWN" : "HOME");
  const targetDeviceName = () => {
    const t = effectiveTarget();
    if (t === "d101_ios26") return "iPhone 7 · Intel (iOS 26.7.5 · Beta · Experimental)";
    if (t === "d111_ios26") return "iPhone 7 Plus · Intel (iOS 26.7.5 · Beta)";
    if (t === "d10_ios26") return "iPhone 7 · Qualcomm (iOS 26.7.5 · Beta · Experimental)";
    if (t === "d11_ios26") return "iPhone 7 Plus · Qualcomm (iOS 26.7.5 · Beta · Experimental)";
    if (t === "d101_ios18") return "iPhone 7 · Intel (Experimental)";
    if (t === "d111_ios18") return "iPhone 7 Plus · Intel";
    if (t === "d10_ios18") return "iPhone 7 · Qualcomm (Experimental)";
    if (t === "d11_ios18") return "iPhone 7 Plus · Qualcomm (Experimental)";
    if (t === "n66_ios16") return "iPhone 6s Plus";
    return "iPhone 6s";
  };

  const api = async (path, opts = {}) => {
    const headers = new Headers(opts.headers || {});
    headers.set("X-Gui-Token", TOKEN);
    if (opts.body && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const res = await fetch(path, { ...opts, headers });
    const data = await res.json().catch(() => ({}));
    return { ok: res.ok, status: res.status, data };
  };

  const el = (tag, cls, txt) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (txt !== undefined && txt !== null) n.textContent = String(txt);
    return n;
  };

  const dayFmt = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
  const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  const shortDtFmt = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });

  const copyTimers = new WeakMap();
  let lastCopyMsg = "";
  const legacyCopy = (text) => {
    const prev = document.activeElement;
    const ta = Object.assign(document.createElement("textarea"), { value: text });
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;inset-block-start:0;opacity:0";
    document.body.append(ta);
    ta.select();
    try {
      return document.execCommand("copy");
    } finally {
      ta.remove();
      if (prev && typeof prev.focus === "function") prev.focus({ preventScroll: true });
    }
  };
  const reportCopy = (button, ok) => {
    const tip = button.nextElementSibling;
    clearTimeout(copyTimers.get(button));
    button.removeAttribute("data-copied");
    button.removeAttribute("data-failed");
    let msg = ok ? "Copied" : "Copy failed";
    if (msg === lastCopyMsg) msg += "\u00A0";
    lastCopyMsg = msg;
    if (tip) tip.textContent = "";
    void button.offsetWidth;
    button.setAttribute(ok ? "data-copied" : "data-failed", "");
    if (tip) requestAnimationFrame(() => { tip.textContent = msg; });
    copyTimers.set(button, setTimeout(() => {
      button.removeAttribute("data-copied");
      button.removeAttribute("data-failed");
      if (tip) tip.textContent = "";
    }, 1800));
  };
  const performCopy = async (button, target) => {
    const rawOverride = target.dataset ? (target.dataset.copyValue || "") : "";
    const text = rawOverride
      ? rawOverride.trim()
      : (target.matches("input, textarea") ? target.value.trim() : target.innerText.trim());
    if (!text || text === "-") {
      reportCopy(button, false);
      return;
    }
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
      } else if (!legacyCopy(text)) {
        throw new Error("Copy failed");
      }
      reportCopy(button, true);
    } catch {
      if (legacyCopy(text)) reportCopy(button, true);
      else reportCopy(button, false);
    }
  };
  if ("CommandEvent" in window) {
    document.addEventListener("command", (event) => {
      if (event.command === "--copy" && event.source && event.target) {
        performCopy(event.source, event.target);
      }
    }, true);
  } else {
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented) return;
      const btn = event.target.closest('button[command="--copy"]');
      if (!btn) return;
      const target = document.getElementById(btn.getAttribute("commandfor") || "");
      if (target) performCopy(btn, target);
    });
  }

  const appendLinkified = (parent, text) => {
    const str = String(text || "");
    const re = /(https?:\/\/[^\s<>"']+)/g;
    let last = 0;
    let m;
    while ((m = re.exec(str)) !== null) {
      if (m.index > last) parent.append(document.createTextNode(str.slice(last, m.index)));
      let u = m[0];
      let trail = "";
      while (/[.,!?;:)\]]$/.test(u)) {
        trail = u.slice(-1) + trail;
        u = u.slice(0, -1);
      }
      try {
        const parsed = new URL(u);
        if (parsed.protocol === "http:" || parsed.protocol === "https:") {
          const a = el("a", "", u);
          a.href = parsed.href;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          parent.append(a);
        } else {
          parent.append(document.createTextNode(u));
        }
      } catch {
        parent.append(document.createTextNode(u));
      }
      if (trail) parent.append(document.createTextNode(trail));
      last = m.index + m[0].length;
    }
    if (last < str.length) parent.append(document.createTextNode(str.slice(last)));
  };

  const switchTab = (tab) => {
    activeTab = tab;
    document.querySelectorAll(".nav-btn").forEach((b) => {
      b.setAttribute("aria-selected", b.dataset.tab === tab ? "true" : "false");
    });
    document.querySelectorAll(".pane").forEach((p) => {
      p.hidden = p.id !== `tab-${tab}`;
    });
    const sb = document.getElementById("app-sidebar");
    const mobBtn = document.getElementById("sb-mobile-btn");
    if (sb) sb.classList.remove("open");
    if (mobBtn) mobBtn.setAttribute("aria-expanded", "false");
    if (tab === "messages") {
      hideMsgToast();
      prefillTopicDevice();
      loadForumTopics(false);
      syncCrashDrawer(true);
    } else {
      if (msgPollTimer) {
        clearInterval(msgPollTimer);
        msgPollTimer = null;
      }
      if (tab === "forum") {
        loadForumStatus();
      }
    }
  };

  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });

  const sbEl = document.getElementById("app-sidebar");
  const sbMobBtn = document.getElementById("sb-mobile-btn");
  if (sbMobBtn && sbEl) {
    sbMobBtn.addEventListener("click", () => {
      const open = sbEl.classList.toggle("open");
      sbMobBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && sbEl.classList.contains("open")) {
        sbEl.classList.remove("open");
        sbMobBtn.setAttribute("aria-expanded", "false");
        sbMobBtn.focus();
      }
    });
  }

  const lightboxDlg = document.getElementById("img-lightbox-dialog");
  const lightboxImg = document.getElementById("img-lightbox-el");
  const lightboxName = document.getElementById("img-lightbox-name");
  const openLightbox = (src, name) => {
    if (!lightboxDlg || !lightboxImg) return;
    lightboxImg.src = src;
    lightboxImg.alt = name || "Attachment preview";
    if (lightboxName) lightboxName.textContent = name || "";
    if (!lightboxDlg.open) lightboxDlg.showModal();
  };
  document.getElementById("img-lightbox-close")?.addEventListener("click", () => lightboxDlg?.close());
  lightboxDlg?.addEventListener("click", (e) => {
    if (e.target === lightboxDlg) lightboxDlg.close();
  });

  const logDockEl = document.getElementById("log-dock");
  const logBodyEl = document.getElementById("log-body");
  const logSplitterEl = document.getElementById("splitter");
  const logToggleBtn = document.getElementById("log-toggle-btn");
  const setLogExpanded = (open) => {
    logExpanded = Boolean(open);
    if (logDockEl) logDockEl.classList.toggle("collapsed", !logExpanded);
    if (logBodyEl) logBodyEl.hidden = !logExpanded;
    if (logSplitterEl) logSplitterEl.hidden = !logExpanded;
    if (logToggleBtn) logToggleBtn.setAttribute("aria-expanded", logExpanded ? "true" : "false");
    if (logExpanded && consoleFollow) {
      requestAnimationFrame(scrollConsoleToBottom);
    }
  };
  logToggleBtn?.addEventListener("click", () => setLogExpanded(!logExpanded));

  const saveUiPrefs = (patch) => {
    try {
      api("/api/ui_prefs", { method: "POST", body: JSON.stringify(patch) }).catch(() => {});
    } catch {}
  };

  const themeBtn = document.getElementById("theme-toggle");
  let isLight = false;
  try { isLight = localStorage.getItem("yigitz_gui_theme") === "light"; } catch {}
  const applyTheme = () => {
    if (isLight) {
      document.documentElement.setAttribute("data-theme", "light");
      themeBtn.textContent = "Light";
    } else {
      document.documentElement.removeAttribute("data-theme");
      themeBtn.textContent = "Dark";
    }
  };
  applyTheme();
  themeBtn.addEventListener("click", () => {
    isLight = !isLight;
    const th = isLight ? "light" : "dark";
    try { localStorage.setItem("yigitz_gui_theme", th); } catch {}
    saveUiPrefs({ theme: th });
    applyTheme();
  });

  const splitter = document.getElementById("splitter");
  const logDock = document.getElementById("log-dock");
  let dragging = false;
  splitter.addEventListener("mousedown", () => { dragging = true; });
  window.addEventListener("mouseup", () => { dragging = false; });
  window.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const h = Math.max(110, Math.min(window.innerHeight * 0.65, window.innerHeight - e.clientY));
    logDock.style.height = `${Math.round(h)}px`;
  });

  const pinPower = document.getElementById("pin-power");
  const pinHome = document.getElementById("pin-home");
  const dfuTitle = document.getElementById("dfu-step-title");
  const dfuDesc = document.getElementById("dfu-step-desc");
  const dfuCount = document.getElementById("dfu-countdown");
  const dfuBar = document.getElementById("dfu-bar");
  const dfuSyncState = document.getElementById("dfu-sync-state");
  const dfuStartBtn = document.getElementById("dfu-start-btn");
  const dfuResetBtn = document.getElementById("dfu-reset-btn");

  const setDfuPins = (powerOn, homeOn) => {
    pinPower.classList.toggle("active", powerOn);
    pinHome.classList.toggle("active", homeOn);
  };

  const stopManualDfu = () => {
    if (manualDfuTimer) {
      clearInterval(manualDfuTimer);
      manualDfuTimer = null;
    }
    setDfuPins(false, false);
    dfuStartBtn.disabled = false;
    dfuResetBtn.disabled = true;
  };

  const targetSelect = document.getElementById("target-select");
  if (targetSelect) {
    targetSelect.value = selectedTarget;
    targetSelect.addEventListener("change", () => {
      selectedTarget = targetSelect.value || "auto";
      try { localStorage.setItem("yigitz_gui_target", selectedTarget); } catch {}
      syncTargetUI();
      refreshStatus();
    });
  }

  const targetPrepReady = () => {
    if (!wsStatus) return false;
    const t = effectiveTarget();
    if (t === "d111_ios26") return Boolean(wsStatus.prepare_ready_a10_d111_ios26);
    if (t === "d101_ios26") return Boolean(wsStatus.prepare_ready_a10_d101_ios26);
    if (t === "d11_ios26") return Boolean(wsStatus.prepare_ready_a10_d11_ios26);
    if (t === "d10_ios26") return Boolean(wsStatus.prepare_ready_a10_d10_ios26);
    if (t === "d111_ios18") return Boolean(wsStatus.prepare_ready_a10);
    if (t === "d101_ios18") return Boolean(wsStatus.prepare_ready_a10_d101);
    if (t === "d11_ios18") return Boolean(wsStatus.prepare_ready_a10_d11);
    if (t === "d10_ios18") return Boolean(wsStatus.prepare_ready_a10_d10);
    if (t === "n66_ios16") return Boolean(wsStatus.prepare_ready_a9_n66);
    return Boolean(wsStatus.prepare_ready_a9);
  };

  const targetBundleReady = () => {
    if (!wsStatus) return false;
    const t = effectiveTarget();
    if (t === "d111_ios26") return Boolean(wsStatus.has_a10_bundle_d111_ios26);
    if (t === "d101_ios26") return Boolean(wsStatus.has_a10_bundle_d101_ios26);
    if (t === "d11_ios26") return Boolean(wsStatus.has_a10_bundle_d11_ios26);
    if (t === "d10_ios26") return Boolean(wsStatus.has_a10_bundle_d10_ios26);
    if (t === "d111_ios18") return Boolean(wsStatus.has_a10_bundle_d111);
    if (t === "d101_ios18") return Boolean(wsStatus.has_a10_bundle_d101);
    if (t === "d11_ios18") return Boolean(wsStatus.has_a10_bundle_d11);
    if (t === "d10_ios18") return Boolean(wsStatus.has_a10_bundle_d10);
    return Boolean(wsStatus.has_boot_block);
  };

  const syncTargetUI = () => {
    const t = effectiveTarget();
    const a10 = isA10Target();
    const ios26 = isIos26Target();
    const sec = secBtnLabel();
    const devNm = targetDeviceName();
    const fTgt = document.getElementById("fact-target");
    const heroTitle = document.getElementById("hero-device-title");
    const heroIos = document.getElementById("hero-ios-ver");
    const baseLbl = t === "d101_ios26" ? "iPhone 7 Intel (iOS 26 · Exp.)"
      : t === "d111_ios26" ? "iPhone 7 Plus Intel (iOS 26)"
      : t === "d10_ios26" ? "iPhone 7 QCOM (iOS 26 · Exp.)"
      : t === "d11_ios26" ? "iPhone 7 Plus QCOM (iOS 26 · Exp.)"
      : t === "d101_ios18" ? "iPhone 7 Intel (Exp.)"
      : t === "d111_ios18" ? "iPhone 7 Plus Intel"
      : t === "d10_ios18" ? "iPhone 7 QCOM (Exp.)"
      : t === "d11_ios18" ? "iPhone 7 Plus QCOM (Exp.)"
      : t === "n66_ios16" ? "iPhone 6s Plus"
      : "iPhone 6s";
    const iosLbl = ios26 ? "iOS 26.7.5 (Beta)" : (a10 ? "iOS 18.7.12" : "iOS 16.7.16");
    if (fTgt) {
      fTgt.textContent = selectedTarget === "auto" ? `${baseLbl} (auto)` : baseLbl;
    }
    if (heroTitle) heroTitle.textContent = devNm;
    if (heroIos) heroIos.textContent = iosLbl;
    const betaBanner = document.getElementById("ios26-beta-banner");
    if (!ios26) ios26BetaDismissed = false;
    if (betaBanner) betaBanner.hidden = !ios26 || ios26BetaDismissed;
    const dPrep = document.getElementById("desc-prepare");
    const dInst = document.getElementById("desc-install");
    const dBoot = document.getElementById("desc-boot");
    if (dPrep) {
      dPrep.textContent = a10
        ? (ios26
            ? `Download live Apple IPSWs and build ${iosLbl} images for ${devNm}. Beta: unstable, some features might not work. I recommend iOS 18.7.12.`
            : `Download live Apple IPSWs and build ${iosLbl} images for ${devNm}.`)
        : `Download IPSWs and build iOS 16.7.16 images for ${devNm}.`;
    }
    if (dInst) {
      dInst.textContent = a10
        ? (isQualcommA10Target()
            ? `Experimental Qualcomm ${devNm.replace(" (Experimental)", "")} ${iosLbl} install via DFU (untested on live hardware). Requires stock iOS 15.8.8.${ios26 ? " Unstable; I recommend iOS 18.7.12." : ""}`
            : (isD101Target()
                ? `Experimental Intel iPhone 7 (D101AP) ${iosLbl} install via DFU. Requires stock iOS 15.8.8.${ios26 ? " Unstable; I recommend iOS 18.7.12." : ""}`
                : `Install ${iosLbl} via DFU. Requires stock iOS 15.8.8.${ios26 ? " Unstable; some features might not work. I recommend iOS 18.7.12." : ""}`))
        : `Install iOS 16.7.16 on ${devNm} (TSMC & Samsung) via DFU and save boot block. Requires stock iOS 15.8.8.`;
    }
    if (dBoot) {
      dBoot.textContent = a10
        ? (ios26
            ? `Tethered boot ${devNm} into ${iosLbl}. Unstable; some features might not work.`
            : `Tethered boot ${devNm} into ${iosLbl}.`)
        : `Tethered boot ${devNm} into iOS 16.7.16.`;
    }
    const rowPatch = document.getElementById("row-patch");
    if (rowPatch) rowPatch.hidden = ios26;
    const descPatch = document.getElementById("desc-patch");
    if (descPatch) {
      descPatch.textContent = a10
        ? "Apply VoLTE, call mic, Carrier Bundles, and system fixes over USB (keeps all data)."
        : "Apply kernel, DeviceTree, and system fixes over USB SSH.";
    }
    const rowUpgrade = document.getElementById("row-upgrade");
    if (rowUpgrade) rowUpgrade.hidden = !a10;
    const ssvWrap = document.getElementById("opt-ssv-wrap");
    if (ssvWrap) ssvWrap.hidden = a10;
    const sshRd = document.getElementById("btn-ssh-rd");
    if (sshRd) sshRd.hidden = a10;
    const lblBlock = document.getElementById("lbl-block");
    if (lblBlock) lblBlock.textContent = a10 ? "Overlay" : "Boot Block";
    const mainPhoneImg = document.getElementById("main-phone-img");
    const dfuPhoneImg = document.getElementById("dfu-phone-img");
    const dfuFrame = document.getElementById("dfu-frame");
    const imgSrc = a10 ? "/assets/iphone7plus.png" : "/assets/iphone6s.png";
    if (mainPhoneImg && !mainPhoneImg.src.endsWith(imgSrc)) {
      mainPhoneImg.src = imgSrc;
      mainPhoneImg.alt = devNm;
    }
    if (dfuPhoneImg && !dfuPhoneImg.src.endsWith(imgSrc)) {
      dfuPhoneImg.src = imgSrc;
      dfuPhoneImg.alt = `${devNm} DFU`;
    }
    if (dfuFrame) dfuFrame.classList.toggle("a10", a10);
    if (pinHome) pinHome.textContent = a10 ? "VOL DOWN" : "HOME";
    if (!scriptWaitingDfu && !scriptInDfuCountdown && !manualDfuTimer) {
      dfuDesc.textContent = `Use a USB-A to Lightning cable. Hold POWER + ${sec} for 4 seconds on ${devNm}, then release POWER and keep holding ${sec} for 10 seconds.`;
    }
    syncWorkflowGuide();
  };

  const syncWorkflowGuide = () => {
    const a10 = isA10Target();
    const ios26 = isIos26Target();
    const devNm = targetDeviceName();
    const prepReady = targetPrepReady();
    const step1DoneA10 = Boolean(a10 && wsStatus && (ios26 ? wsStatus.install_state_a10_ios26 : wsStatus.install_state_a10));
    const hasInstalledBundle = targetBundleReady();
    const iosVer = (devStatus && devStatus.connected && devStatus.ios_version) ? String(devStatus.ios_version) : "";
    const alreadyTargetIos = ios26 ? iosVer.startsWith("26.") : (a10 ? iosVer.startsWith("18.") : iosVer.startsWith("16."));
    const a9OnStock15 = !a10 && iosVer.startsWith("15.");
    const installedReady = prepReady && !step1DoneA10 && !a9OnStock15 && (hasInstalledBundle || alreadyTargetIos);

    let s1 = "next", s2 = "idle", s3 = "idle";
    let hint = ios26
      ? `Beta notice: I recommend iOS 18.7.12 for daily use. Step 1: Click Prepare to build the iOS 26.7.5 (Beta) image for ${devNm}.`
      : `Step 1: Click Prepare to download files and build the ${a10 ? "iOS 18.7.12" : "iOS 16.7.16"} image for ${devNm}.`;
    if (prepReady && step1DoneA10) {
      s1 = "done"; s2 = "next"; s3 = "idle";
      hint = `Step 1/2 of Install is done. Click Install to finish Step 2/2 on ${devNm}.`;
    } else if (installedReady) {
      s1 = "done"; s2 = "done"; s3 = "next";
      hint = `Prepare is ready and ${devNm} is set up. Click Boot whenever the phone powers off.`;
    } else if (prepReady) {
      s1 = "done"; s2 = "next"; s3 = "idle";
      hint = `Prepare is ready. Connect ${devNm} on stock iOS 15.8.8 and click Install.`;
    }

    const setStep = (stepNum, st, badgeTxt) => {
      const gs = document.getElementById(`gstep-${stepNum}`);
      if (gs) gs.dataset.state = st;
      const key = stepNum === 1 ? "prepare" : (stepNum === 2 ? "install" : "boot");
      const row = document.getElementById(`row-${key}`);
      const badge = document.getElementById(`badge-${key}`);
      const btn = document.getElementById(`btn-${key}`);
      if (row) row.dataset.state = st;
      if (badge) {
        badge.dataset.state = st;
        badge.textContent = badgeTxt;
      }
      if (btn) {
        btn.classList.toggle("btn-accent", st === "next");
      }
    };

    setStep(1, s1, s1 === "done" ? "Ready" : "Next");
    setStep(2, s2, s2 === "done" ? "Done" : (s2 === "next" ? (step1DoneA10 ? "Step 2/2" : "Next") : "Step 2"));
    setStep(3, s3, s3 === "next" ? "Next" : "Step 3");

    const rowUp = document.getElementById("row-upgrade");
    const badgeUp = document.getElementById("badge-upgrade");
    const descUp = document.getElementById("desc-upgrade");
    const btnUp = document.getElementById("btn-upgrade");
    if (a10 && rowUp) {
      const upPrep26 = ios26PrepReadyForBoard();
      const devMode = (lastDevice && lastDevice.mode) ? String(lastDevice.mode) : "";
      const knownOn26 = iosVer.startsWith("26.");
      const knownOn18 = iosVer.startsWith("18.");
      const inRecOrDfu = devMode === "Recovery" || devMode === "DFU";
      const upDone26 = knownOn26 || (!knownOn18 && !inRecOrDfu && isIos26Target() && ios26InstalledForBoard());
      const on18 = knownOn18 || (!knownOn26 && ios18InstalledForBoard());
      let upState = "idle";
      let upBadge = "Keep Data";
      let upDesc = "Already on yigitzra1n iOS 18.7.12? Upgrade in place to iOS 26.7.5 in one DFU step without erasing your photos, apps, or settings.";
      if (upDone26) {
        upState = "done";
        upBadge = "On iOS 26";
        upDesc = "iOS 26.7.5 is already installed for this device. Use Boot to start iOS 26.7.5.";
      } else if (upPrep26 && on18) {
        upState = "next";
        upBadge = "Ready · Keep Data";
        upDesc = "iOS 18 install detected & iOS 26.7.5 images are ready. Click Upgrade to replace YGRoot18 with YGRoot26 in one DFU step while keeping all data.";
      } else if (!upPrep26) {
        upState = "idle";
        upBadge = "Prep 26 First";
        upDesc = "Select the iOS 26.7.5 target and run Prepare first, then click Upgrade to move from iOS 18.7.12 to iOS 26.7.5 without erasing your data.";
      }
      rowUp.dataset.state = upState;
      if (badgeUp) {
        badgeUp.dataset.state = upState;
        badgeUp.textContent = upBadge;
      }
      if (descUp) descUp.textContent = upDesc;
      if (btnUp) btnUp.classList.toggle("btn-accent", upState === "next");
    }

    const hintEl = document.getElementById("guide-hint");
    if (hintEl) hintEl.textContent = hint;
  };

  const resetDfuUI = () => {
    stopManualDfu();
    scriptWaitingDfu = false;
    scriptInDfuCountdown = false;
    const sec = secBtnLabel();
    const devNm = targetDeviceName();
    dfuSyncState.textContent = runningCmd ? `Attached: yigitzra1n ${runningCmd}` : "Manual mode";
    dfuTitle.textContent = `Enter DFU Mode (${devNm})`;
    dfuDesc.textContent = `Use a USB-A to Lightning cable. Hold POWER + ${sec} for 4 seconds, then release POWER and keep holding ${sec} for 10 seconds.`;
    dfuCount.textContent = "--";
    dfuBar.style.width = "0%";
    dfuStartBtn.textContent = "Start Guided DFU";
  };

  const cableSlots = [
    {
      el: document.getElementById("cable-banner"),
      title: document.getElementById("cable-banner-title"),
      desc: document.getElementById("cable-banner-desc"),
      dismiss: document.getElementById("cable-banner-dismiss"),
    },
    {
      el: document.getElementById("cable-banner-dfu"),
      title: document.getElementById("cable-banner-dfu-title"),
      desc: document.getElementById("cable-banner-dfu-desc"),
      dismiss: document.getElementById("cable-banner-dfu-dismiss"),
    },
  ];
  let cableHintTimer = null;

  const clearCableHintTimer = () => {
    if (cableHintTimer) {
      clearTimeout(cableHintTimer);
      cableHintTimer = null;
    }
  };

  const showCableBanner = (title, desc) => {
    clearCableHintTimer();
    const t = title || "Unplug & replug cable";
    const d = desc || "Wait ~1s, plug back in. Do not hold buttons.";
    for (const s of cableSlots) {
      if (!s.el) continue;
      if (s.title) s.title.textContent = t;
      if (s.desc) s.desc.textContent = d;
      s.el.hidden = false;
    }
  };

  const hideCableBanner = () => {
    clearCableHintTimer();
    for (const s of cableSlots) {
      if (s.el) s.el.hidden = true;
    }
  };

  for (const s of cableSlots) {
    s.dismiss?.addEventListener("click", hideCableBanner);
  }

  const parseScriptLineForCable = (line) => {
    const s = String(line || "").trim();
    if (!s) return;

    const progressCleared =
      /PongoOS USB active|PongoOS ready|Connected to PongoOS|Booting kernel|Booting installer|Booting Step|Stage-2 DFU detected|Found stage-2|Uploading|Sending |Waiting for SSH|SSH connected|SSH ready|APFS split verified|Install & APFS split complete|^\[(3|4|5)\/5\]|^===\s|\[\+\]\s+(Boot|Connected|Stage|STEP|DFU mode detected|DFU mode auto-detected|PongoOS|Uploaded|Sent|Installed)/i.test(s);
    if (progressCleared) {
      hideCableBanner();
      return;
    }

    // Never pop up the cable banner on passive parenthetical tips like "(Wait ~5s; if ...)"
    if (/^\((Wait|If |Note:|Tip:)/i.test(s)) return;

    const isCableLine =
      /unplug\s*(&|and|\/)?\s*re-?plug|briefly unplug|kabloyu çıkar|replug USB-A|replug Lightning/i.test(s);
    if (!isCableLine) return;

    // Only trigger on explicit warning/action prompts, never informational prose
    const isActionPrompt = /^\[!\]|NOW\b|waiting for USB re-enumeration|re-enter (clean )?DFU|kabloyu çıkar/i.test(s);
    if (!isActionPrompt) return;

    const keepButtonsOff = /do NOT hold buttons|do NOT button-reset/i.test(s);
    const needsDfu = /re-enter (clean )?DFU/i.test(s);
    const title = needsDfu
      ? "Unplug & replug cable, then re-enter DFU"
      : "Briefly unplug & replug Lightning cable (1s)";
    const desc = needsDfu
      ? "Unplug the USB-A to Lightning cable, plug it back in, and enter DFU cleanly."
      : (keepButtonsOff
        ? "Unplug for ~1 second and plug back in now — do NOT hold any phone buttons."
        : "Unplug for ~1 second and plug back in now (use a direct USB-A to Lightning cable).");

    showCableBanner(title, desc);
  };

  const parseScriptLineForDfu = (line) => {
    const s = String(line || "").trim();
    if (!s) return;

    const lineIs26 = s.includes("26.7.5") || s.includes("iOS 26") || s.includes("_ios26");
    const lineIs18 = s.includes("18.7.12") || s.includes("iOS 18") || s.includes("_ios18");
    const suf = lineIs26 ? "ios26" : (lineIs18 ? "ios18" : (isIos26Target() ? "ios26" : "ios18"));

    if (s.includes("D10AP") || s.includes("iPhone 7 (Qualcomm") || s.includes("iPhone 7 · Qualcomm")) {
      const nextT = `d10_${suf}`;
      if (lastDetectedTarget !== nextT) {
        lastDetectedTarget = nextT;
        syncTargetUI();
      }
    } else if (s.includes("D11AP") || s.includes("iPhone 7 Plus (Qualcomm") || s.includes("iPhone 7 Plus · Qualcomm")) {
      const nextT = `d11_${suf}`;
      if (lastDetectedTarget !== nextT) {
        lastDetectedTarget = nextT;
        syncTargetUI();
      }
    } else if (s.includes("iPhone 7 (Experimental)") || s.includes("D101AP") || s.includes("iPhone 7 · Intel")) {
      const nextT = `d101_${suf}`;
      if (lastDetectedTarget !== nextT) {
        lastDetectedTarget = nextT;
        syncTargetUI();
      }
    } else if (s.includes("iPhone 7 Plus") || (s.includes("VOLUME DOWN") && !isA10Target())) {
      const nextT = `d111_${suf}`;
      if (lastDetectedTarget !== nextT) {
        lastDetectedTarget = nextT;
        syncTargetUI();
      }
    } else if (s.includes("iPhone 6s Plus") || s.includes("N66AP") || s.includes("N66mAP")) {
      if (lastDetectedTarget !== "n66_ios16") {
        lastDetectedTarget = "n66_ios16";
        syncTargetUI();
      }
    } else if (s.includes("iPhone 6s") && s.includes("HOME")) {
      if (lastDetectedTarget !== "n71_ios16") {
        lastDetectedTarget = "n71_ios16";
        syncTargetUI();
      }
    }

    if (s.includes("Waiting for DFU") || s.includes("press [Enter] for Guided DFU")) {
      if (scriptWaitingDfu || scriptInDfuCountdown) return;
      stopManualDfu();
      scriptWaitingDfu = true;
      scriptInDfuCountdown = false;
      const sec = secBtnLabel();
      const devNm = targetDeviceName();
      dfuSyncState.textContent = `Script waiting (${runningCmd || "dfu"})`;
      dfuTitle.textContent = `Ready for Guided DFU (${devNm})`;
      dfuDesc.textContent = `Put ${devNm} into DFU manually, or click Start to begin the script's 4s POWER+${sec} + 10s ${sec} countdown.`;
      dfuCount.textContent = "GO";
      dfuBar.style.width = "0%";
      dfuStartBtn.textContent = "Start Guided DFU";
      dfuStartBtn.disabled = false;
      dfuResetBtn.disabled = true;
      setDfuPins(false, false);
      if (activeTab !== "dfu" && activeTab !== "messages") switchTab("dfu");
      return;
    }

    if (s.includes("Get ready! Countdown starts in")) {
      scriptWaitingDfu = false;
      scriptInDfuCountdown = true;
      const sec = secBtnLabel();
      dfuSyncState.textContent = `Synced with yigitzra1n ${runningCmd}`;
      dfuTitle.textContent = "Get Ready";
      dfuDesc.textContent = `Place fingers on POWER (right side) and ${sec}.`;
      dfuStartBtn.disabled = true;
      setDfuPins(false, false);
      return;
    }

    const readyM = s.match(/^([1-3])\.\.\.$/);
    if (scriptInDfuCountdown && readyM) {
      dfuCount.textContent = `${readyM[1]}s`;
      dfuBar.style.width = `${Math.round(((4 - Number(readyM[1])) / 17) * 100)}%`;
      return;
    }

    if (s.includes("STEP 1: Hold POWER +")) {
      scriptInDfuCountdown = true;
      const sec = s.includes("VOLUME DOWN") ? "VOLUME DOWN" : secBtnLabel();
      dfuTitle.textContent = `Hold POWER + ${sec} (4s)`;
      dfuDesc.textContent = `Keep holding both POWER and ${sec} together.`;
      dfuCount.textContent = "4s";
      setDfuPins(true, true);
      return;
    }

    const s1 = s.match(/\((\d+)\/4 sec\s*—\s*(\d+)s left\)/);
    if (s1) {
      const done = Number(s1[1]);
      const left = Number(s1[2]);
      const sec = secBtnLabel();
      dfuCount.textContent = `${left}s`;
      dfuBar.style.width = `${Math.round(((3 + done) / 17) * 100)}%`;
      setDfuPins(left > 0, true);
      if (left === 0) {
        dfuTitle.textContent = "Release POWER Now";
        dfuDesc.textContent = `Release POWER and keep holding ${sec}.`;
      }
      return;
    }

    if (s.includes("STEP 2: Release POWER")) {
      scriptInDfuCountdown = true;
      const sec = s.includes("VOLUME DOWN") ? "VOLUME DOWN" : secBtnLabel();
      dfuTitle.textContent = `Keep Holding ${sec} (10s)`;
      dfuDesc.textContent = `Release POWER immediately. Keep holding only ${sec}.`;
      dfuCount.textContent = "10s";
      setDfuPins(false, true);
      return;
    }

    const s2 = s.match(/\((\d+)\/10 sec\s*—\s*(\d+)s left\)/);
    if (s2) {
      const done = Number(s2[1]);
      const left = Number(s2[2]);
      dfuCount.textContent = `${left}s`;
      dfuBar.style.width = `${Math.round(((7 + done) / 17) * 100)}%`;
      setDfuPins(false, true);
      return;
    }

    if (s.includes("DFU mode detected") || s.includes("DFU mode auto-detected") || s.includes("Device is already in DFU")) {
      scriptWaitingDfu = false;
      scriptInDfuCountdown = false;
      stopManualDfu();
      dfuSyncState.textContent = runningCmd ? `Running: yigitzra1n ${runningCmd}` : "DFU Ready";
      dfuTitle.textContent = "DFU Mode Detected";
      dfuDesc.textContent = "Release all buttons. Watch the Debug Log below for progress.";
      dfuCount.textContent = "OK";
      dfuBar.style.width = "100%";
      setDfuPins(false, false);
    }
  };

  dfuStartBtn.addEventListener("click", async () => {
    if (runningCmd && scriptWaitingDfu) {
      dfuStartBtn.disabled = true;
      scriptWaitingDfu = false;
      scriptInDfuCountdown = true;
      await api("/api/stdin", { method: "POST", body: JSON.stringify({ text: "\n" }) });
      return;
    }

    stopManualDfu();
    dfuStartBtn.disabled = true;
    dfuResetBtn.disabled = false;
    const manualInRecovery = Boolean(devStatus && devStatus.connected && devStatus.mode === "Recovery");
    let manualRebootSent = false;
    let lastManualPollSec = 0;
    dfuSyncState.textContent = manualInRecovery ? "Guided DFU only (auto-reboot)" : "Guided DFU only";
    const t0 = performance.now();
    const tick = () => {
      const sec = (performance.now() - t0) / 1000;
      const btn2 = secBtnLabel();
      dfuBar.style.width = `${Math.min(100, (sec / 17) * 100)}%`;
      if (sec < 3) {
        setDfuPins(false, false);
        dfuTitle.textContent = "Get Ready";
        dfuDesc.textContent = `Place fingers on POWER (right side) and ${btn2}.`;
        dfuCount.textContent = `${Math.ceil(3 - sec)}s`;
      } else if (sec < 7) {
        if (manualInRecovery && !manualRebootSent && sec >= 5.0) {
          manualRebootSent = true;
          api("/api/dfu_reboot", { method: "POST", body: "{}" })
            .then((res) => {
              if (!res.ok) {
                dfuSyncState.textContent = `Reboot failed: ${(res.data && res.data.error) || "check USB"}`;
              }
            })
            .catch(() => {});
        }
        setDfuPins(true, true);
        dfuTitle.textContent = `Hold POWER + ${btn2} (4s)`;
        dfuDesc.textContent = "Keep holding both buttons together.";
        dfuCount.textContent = `${Math.ceil(7 - sec)}s`;
      } else if (sec < 17) {
        setDfuPins(false, true);
        dfuTitle.textContent = `Keep Holding ${btn2} (10s)`;
        dfuDesc.textContent = `Release POWER immediately and keep holding ${btn2}.`;
        dfuCount.textContent = `${Math.ceil(17 - sec)}s`;
        if (sec >= 10 && sec - lastManualPollSec >= 1.5) {
          lastManualPollSec = sec;
          refreshDevice();
        }
      } else {
        stopManualDfu();
        dfuTitle.textContent = `Release ${btn2}`;
        dfuDesc.textContent = "If the screen stayed black, DFU mode should appear shortly. No command will run automatically.";
        dfuCount.textContent = "0s";
        refreshDevice();
      }
    };
    tick();
    manualDfuTimer = setInterval(tick, 100);
  });

  dfuResetBtn.addEventListener("click", resetDfuUI);

  const consoleOut = document.getElementById("console-out");
  const scrollConsoleToBottom = () => {
    lastAutoScrollAt = performance.now();
    consoleOut.scrollTop = consoleOut.scrollHeight;
    lastConsoleScrollTop = consoleOut.scrollTop;
  };
  consoleOut.addEventListener("scroll", () => {
    const st = consoleOut.scrollTop;
    const gap = consoleOut.scrollHeight - st - consoleOut.clientHeight;
    if (gap <= 24) {
      consoleFollow = true;
    } else if (st < lastConsoleScrollTop - 2 || (performance.now() - lastAutoScrollAt > 120)) {
      consoleFollow = false;
    }
    lastConsoleScrollTop = st;
  }, { passive: true });
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => {
      if (consoleFollow) scrollConsoleToBottom();
    }).observe(consoleOut);
  }

  const normalizeEntry = (item) => (
    typeof item === "string" ? { text: item, isErr: false } : { text: String(item.text || item.line || ""), isErr: Boolean(item.isErr || item.is_err) }
  );

  const getAllConsoleText = () => {
    const visible = [];
    for (const raw of logLines) {
      const it = normalizeEntry(raw);
      if (it.isErr && !showErrors) continue;
      visible.push(it.text);
    }
    if (liveLine === null) return visible.join("\n");
    return visible.length ? `${visible.join("\n")}\n${liveLine}` : liveLine;
  };

  const showErrChk = document.getElementById("opt-show-errors");
  if (showErrChk) {
    try { showErrors = localStorage.getItem("yigitz_show_errors") === "1"; } catch {}
    showErrChk.checked = showErrors;
    showErrChk.addEventListener("change", () => {
      showErrors = Boolean(showErrChk.checked);
      try { localStorage.setItem("yigitz_show_errors", showErrors ? "1" : "0"); } catch {}
      renderConsole();
    });
  }

  const renderConsole = () => {
    consoleOut.textContent = getAllConsoleText();
    if (consoleFollow) {
      scrollConsoleToBottom();
      if (!consoleScrollRaf) {
        consoleScrollRaf = requestAnimationFrame(() => {
          consoleScrollRaf = 0;
          if (consoleFollow) scrollConsoleToBottom();
        });
      }
    }
  };

  const syncRunUI = () => {
    document.getElementById("con-stop-btn").disabled = !runningCmd;
    document.querySelectorAll("[data-run]").forEach((b) => {
      b.disabled = Boolean(runningCmd);
    });
    if (runningCmd) {
      const pill = document.getElementById("dev-status");
      const fDev = document.getElementById("fact-device");
      const dfuLive = document.getElementById("dfu-live-mode");
      const busyText = `Running · ${runningCmd}`;
      if (pill) { pill.dataset.state = "busy"; pill.textContent = busyText; }
      if (fDev) { fDev.textContent = busyText; fDev.className = "warn"; }
      if (dfuLive) dfuLive.textContent = busyText;
    }
  };

  const startRun = async (command, args = []) => {
    if (runningCmd) return;
    const prevLines = logLines;
    const prevLive = liveLine;
    logLines = [{ text: `$ yigitzra1n ${command} ${args.join(" ")}`.trim(), isErr: false }];
    liveLine = null;
    consoleFollow = true;
    setLogExpanded(true);
    renderConsole();
    const r = await api("/api/run", {
      method: "POST",
      body: JSON.stringify({ command, args }),
    });
    if (!r.ok) {
      logLines = prevLines;
      liveLine = prevLive;
      renderConsole();
      alert(r.data.error || "Could not start command");
      return;
    }
    runningCmd = command;
    document.getElementById("con-status").textContent = `Running: yigitzra1n ${command}`;
    syncRunUI();
  };

  document.querySelectorAll("[data-run]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cmd = btn.dataset.run;
      const args = [];
      const tgt = effectiveTarget();
      if (["doctor", "prepare", "install", "boot", "clean"].includes(cmd)) {
        if (selectedTarget !== "auto") {
          args.push("--target", selectedTarget);
        } else if (devStatus && devStatus.connected && KNOWN_TARGETS.has(devStatus.target_id)) {
          args.push("--target", devStatus.target_id);
        } else if (cmd === "clean") {
          args.push("--target", tgt);
        }
      }
      if (cmd === "prepare" && isIos26Target(tgt)) {
        if (!confirm(
          "iOS 26.7.5 is in Beta. It is unstable and some features might not work.\n\n" +
          "Are you sure you want to continue? I recommend iOS 18.7.12 for daily use."
        )) {
          return;
        }
      }
      if (cmd === "upgrade") {
        const t26 = upgradeTarget26();
        args.push("--target", t26);
        const labelMap26 = {
          d111_ios26: "iPhone 7 Plus Intel (iOS 26.7.5 · Beta, D111AP)",
          d101_ios26: "iPhone 7 Intel (iOS 26.7.5 · Beta · Experimental, D101AP)",
          d11_ios26: "iPhone 7 Plus Qualcomm (iOS 26.7.5 · Beta · Experimental, D11AP)",
          d10_ios26: "iPhone 7 Qualcomm (iOS 26.7.5 · Beta · Experimental, D10AP)",
        };
        const label26 = labelMap26[t26] || "iPhone 7 / 7 Plus (iOS 26.7.5 · Beta)";
        if (!confirm(
          `iOS 26.7.5 is in Beta. It is unstable and some features might not work.\n` +
          `Are you sure? I recommend iOS 18.7.12 for daily use.\n\n` +
          `Upgrade ${label26} while keeping your Data & User volumes? Back up important data first.`
        )) {
          return;
        }
      }
      if (cmd === "install") {
        const labelMap = {
          d101_ios26: "iPhone 7 Intel (iOS 26.7.5 · Beta · Experimental, D101AP)",
          d111_ios26: "iPhone 7 Plus Intel (iOS 26.7.5 · Beta, D111AP)",
          d10_ios26: "iPhone 7 Qualcomm (iOS 26.7.5 · Beta · Experimental, D10AP)",
          d11_ios26: "iPhone 7 Plus Qualcomm (iOS 26.7.5 · Beta · Experimental, D11AP)",
          d101_ios18: "iPhone 7 Intel (iOS 18.7.12 · Experimental, D101AP)",
          d111_ios18: "iPhone 7 Plus Intel (iOS 18.7.12, D111AP)",
          d10_ios18: "iPhone 7 Qualcomm (iOS 18.7.12 · Experimental / untested hardware, D10AP)",
          d11_ios18: "iPhone 7 Plus Qualcomm (iOS 18.7.12 · Experimental / untested hardware, D11AP)",
          n66_ios16: "iPhone 6s Plus (iOS 16.7.16, TSMC & Samsung)",
          n71_ios16: "iPhone 6s (iOS 16.7.16, TSMC & Samsung)",
        };
        const label = labelMap[tgt] || "iPhone 6s (iOS 16.7.16)";
        const betaNote = isIos26Target(tgt)
          ? "\n\niOS 26.7.5 is in Beta, unstable, and some features might not work. Are you sure? I recommend iOS 18.7.12 for daily use."
          : "";
        if (!confirm(`Install ${label}? This will erase user data on the connected device.${betaNote}`)) {
          return;
        }
      }
      if (cmd === "boot") {
        if (document.getElementById("opt-verbose").checked) args.push("--verbose");
        if (document.getElementById("opt-force")?.checked) args.push("--force");
        if (!isA10Target() && document.getElementById("opt-ssv").checked) args.push("--sealed-ssv");
      } else if (cmd === "patch") {
        if (document.getElementById("opt-rebuild").checked) args.push("--rebuild");
        if (document.getElementById("opt-restore").checked) args.push("--restore");
      }
      startRun(cmd, args);
    });
  });

  document.getElementById("btn-uninstall").addEventListener("click", () => {
    if (confirm("Boot Maintenance SSH RamDisk and reset APFS container? This erases all device data so stock iOS 15.8.8 restores cleanly.")) {
      startRun("uninstall", []);
    }
  });
  document.getElementById("btn-panic-send").addEventListener("click", () => startRun("panic-send", ["--yes"]));
  document.getElementById("btn-pick-ipa").addEventListener("click", async () => {
    const r = await api("/api/pick_file", { method: "POST", body: JSON.stringify({ ext: "ipa" }) });
    if (r.ok && r.data.path) document.getElementById("ipa-path").value = r.data.path;
  });
  document.getElementById("btn-sideload-go").addEventListener("click", () => {
    const p = document.getElementById("ipa-path").value.trim();
    if (!p) { alert("Select or enter an .ipa file path first."); return; }
    startRun("sideload", [p]);
  });
  document.getElementById("btn-sideload-list").addEventListener("click", () => startRun("sideload", ["--list"]));
  document.getElementById("btn-pick-block").addEventListener("click", async () => {
    const r = await api("/api/pick_file", { method: "POST", body: JSON.stringify({ ext: "bin" }) });
    if (r.ok && r.data.path) document.getElementById("block-path").value = r.data.path;
  });
  document.getElementById("btn-import-block").addEventListener("click", () => {
    const p = document.getElementById("block-path").value.trim();
    if (!p) { alert("Select or enter a boot block .bin path first."); return; }
    startRun("import-block", [p]);
  });
  document.getElementById("btn-folder").addEventListener("click", () => api("/api/open_folder", { method: "POST", body: "{}" }));

  document.getElementById("con-clear-btn").addEventListener("click", () => {
    logLines = [];
    liveLine = null;
    consoleFollow = true;
    renderConsole();
  });
  document.getElementById("con-copy-btn").addEventListener("click", async (e) => {
    try {
      await navigator.clipboard.writeText(getAllConsoleText());
      const b = e.currentTarget;
      b.textContent = "Copied";
      setTimeout(() => { b.textContent = "Copy"; }, 1200);
    } catch {}
  });
  document.getElementById("con-stop-btn").addEventListener("click", () => api("/api/stop", { method: "POST", body: "{}" }));
  document.getElementById("stdin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = document.getElementById("stdin-input");
    await api("/api/stdin", { method: "POST", body: JSON.stringify({ text: inp.value + "\n" }) });
    inp.value = "";
  });
  document.getElementById("stdin-enter-btn").addEventListener("click", () => {
    api("/api/stdin", { method: "POST", body: JSON.stringify({ text: "\n" }) });
  });

  const refreshStatus = async () => {
    if (statusPollInFlight) return;
    statusPollInFlight = true;
    try {
      const r = await api("/api/status");
      if (!r.ok) return;
      wsStatus = r.data;
      if (typeof applyServerGuiPrefs === "function") applyServerGuiPrefs(wsStatus.gui_prefs || {});
      document.getElementById("app-ver").textContent = `v${wsStatus.version || "6.0.0"}`;
      document.getElementById("app-plat").textContent = `${wsStatus.platform} ${wsStatus.arch}`;

      const a10 = isA10Target();
      const prepReady = targetPrepReady();
      const fIpsw = document.getElementById("fact-ipsw");
      fIpsw.textContent = a10
        ? (prepReady ? "Ready" : "Run Prepare")
        : (wsStatus.ipsw_ready ? `Ready (${wsStatus.ipsw_count}/3)` : `${wsStatus.ipsw_count}/3`);
      fIpsw.className = (a10 ? prepReady : wsStatus.ipsw_ready) ? "ok" : "warn";

      const fPrep = document.getElementById("fact-prep");
      fPrep.textContent = prepReady ? "Built" : "Not built";
      fPrep.className = prepReady ? "ok" : "warn";

      const fBlk = document.getElementById("fact-block");
      fBlk.textContent = a10
        ? (prepReady ? "Ready" : "Not built")
        : (wsStatus.has_boot_block ? `Saved (${wsStatus.boot_blocks.length})` : "None");
      fBlk.className = (a10 ? prepReady : wsStatus.has_boot_block) ? "ok" : "";
      syncTargetUI();

      document.getElementById("fact-stage").textContent = (isIos26Target() ? wsStatus.install_state_a10_ios26 : (a10 ? wsStatus.install_state_a10 : wsStatus.install_state)) || "Idle";
      renderClientIds(wsStatus.client_id || "");

      if (wsStatus.running_cmd && !runningCmd) {
        runningCmd = wsStatus.running_cmd;
        document.getElementById("con-status").textContent = `Running: yigitzra1n ${runningCmd}`;
        syncRunUI();
      }
      updateMsgHeader();
    } finally {
      statusPollInFlight = false;
    }
  };

  const applyDeviceSnapshot = (snap) => {
    if (!snap || typeof snap !== "object") return;
    if (typeof snap.poll_seq === "number" && snap.poll_seq < lastDevPollSeq) return;
    if (typeof snap.poll_seq === "number") lastDevPollSeq = snap.poll_seq;
    devStatus = snap;
    const mode = devStatus.mode || "No device";
    const low = mode.toLowerCase();
    const state = !devStatus.connected
      ? "disconnected"
      : (low.includes("dfu") || low.includes("pongo") ? "dfu" : (low.includes("recovery") ? "recovery" : "normal"));
    const pill = document.getElementById("dev-status");
    pill.dataset.state = state;

    const parts = [devStatus.connected ? (devStatus.pwnd ? `${mode} (pwned)` : mode) : "No device"];
    if (devStatus.board) parts.push(devStatus.board);
    else if (devStatus.cpid) parts.push(devStatus.cpid);
    if (devStatus.ios_version) parts.push(`iOS ${devStatus.ios_version}`);
    pill.textContent = parts.join(" ");

    const fDev = document.getElementById("fact-device");
    fDev.textContent = devStatus.connected ? parts.join(" ") : "Not connected";
    fDev.className = state === "dfu" ? "ok" : "";

    document.getElementById("dfu-live-mode").textContent = pill.textContent;
    if (state === "dfu" && (manualDfuTimer || scriptWaitingDfu)) {
      stopManualDfu();
      scriptWaitingDfu = false;
      scriptInDfuCountdown = false;
      dfuTitle.textContent = low.includes("pongo") ? "PongoOS Connected" : "DFU Mode Detected";
      dfuDesc.textContent = runningCmd
        ? "Release all buttons. Watch the Debug Log below for progress."
        : "Release all buttons. No command will run automatically.";
      dfuSyncState.textContent = runningCmd ? `Running: yigitzra1n ${runningCmd}` : "DFU Ready (idle)";
      dfuCount.textContent = "OK";
      dfuBar.style.width = "100%";
      setDfuPins(false, false);
    }
    syncTargetUI();
    syncCrashDrawer(false);
  };

  const refreshDevice = async () => {
    if (devicePollInFlight) return;
    devicePollInFlight = true;
    try {
      const r = await api("/api/device");
      if (r.ok) applyDeviceSnapshot(r.data);
    } finally {
      devicePollInFlight = false;
    }
  };

  document.getElementById("btn-refresh").addEventListener("click", () => {
    refreshStatus();
    refreshDevice();
  });

  let idRevealed = false;
  let knownClientId = "";
  const renderClientIds = (cidInput) => {
    if (typeof cidInput === "string" && cidInput && cidInput !== "-") {
      knownClientId = cidInput;
    }
    const realId = knownClientId || (wsStatus && wsStatus.client_id) || "";
    const maskedId = realId.length > 5 ? `${realId.slice(0, 5)}•••••` : realId;
    const display = realId ? (idRevealed ? realId : maskedId) : "-";
    ["fact-client-id", "msg-id-value", "forum-id-value"].forEach((elId) => {
      const node = document.getElementById(elId);
      if (!node) return;
      node.textContent = display;
      node.dataset.copyValue = realId;
    });
    document.querySelectorAll(".id-eye-btn").forEach((btn) => {
      btn.setAttribute("aria-pressed", idRevealed ? "true" : "false");
      btn.setAttribute("aria-label", idRevealed ? "Hide support ID" : "Show support ID");
      const openIcon = btn.querySelector(".eye-open");
      const closedIcon = btn.querySelector(".eye-closed");
      if (openIcon) openIcon.hidden = idRevealed;
      if (closedIcon) closedIcon.hidden = !idRevealed;
    });
  };
  document.querySelectorAll(".id-eye-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      idRevealed = !idRevealed;
      renderClientIds();
    });
  });

  const updateMsgHeader = () => {
    renderClientIds((wsStatus && wsStatus.client_id) || "");
    const inp = document.getElementById("msg-name-input");
    if (inp && document.activeElement !== inp && wsStatus && wsStatus.sender_name !== undefined) {
      inp.value = wsStatus.sender_name;
    }
  };

  const fmtSize = (bytes) => {
    const n = Number(bytes || 0);
    if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
    if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${n} B`;
  };

  const crashDrawer = document.getElementById("crash-drawer");
  const crashListEl = document.getElementById("crash-list");
  const crashStatusEl = document.getElementById("crash-status");
  const crashSourceEl = document.getElementById("crash-source-label");

  const renderCrashList = () => {
    crashListEl.replaceChildren();
    const q = crashSearch.trim().toLowerCase();
    const filtered = crashLogs.filter((item) => {
      if (crashFilter === "panic" && item.category !== "panic") return false;
      if (crashFilter === "crash" && item.category !== "crash") return false;
      if (q && !item.name.toLowerCase().includes(q)) return false;
      return true;
    });
    if (!filtered.length) {
      crashListEl.append(el("div", "crash-status muted", crashLogs.length ? "No matching logs." : "No analytics/crash logs found on device."));
      return;
    }
    for (const item of filtered) {
      const row = el("div", "crash-item");
      const info = el("div", "crash-item-info");
      const nm = el("div", "crash-item-name mono", item.name);
      nm.title = item.name;
      const meta = el("div", "crash-item-meta mono");
      const tag = el("span", `crash-tag ${item.category === "panic" ? "crash-tag-panic" : ""}`, item.category);
      const dtStr = item.mtime ? shortDtFmt.format(new Date(item.mtime * 1000)) : "-";
      meta.append(tag, document.createTextNode(`${fmtSize(item.size)} · ${dtStr}`));
      info.append(nm, meta);

      const isAdded = topicFiles.some((f) => f.kind === "crash" && f.path === item.path);
      const sendBtn = el("button", "btn btn-xs", isAdded ? "Added" : "Attach");
      sendBtn.type = "button";
      if (!isAdded) sendBtn.classList.add("btn-accent");
      sendBtn.addEventListener("click", () => {
        const idx = topicFiles.findIndex((f) => f.kind === "crash" && f.path === item.path);
        const errEl = document.getElementById("msg-error");
        if (idx >= 0) {
          topicFiles.splice(idx, 1);
          renderTopicAttachments();
          renderCrashList();
          return;
        }
        if (topicFiles.length >= 5) {
          if (errEl) { errEl.textContent = "You can attach up to 5 files per topic."; errEl.hidden = false; }
          return;
        }
        topicFiles.push({
          kind: "crash",
          name: item.name,
          size: Number(item.size || 0),
          source: item.source,
          path: item.path,
        });
        const privChk = document.getElementById("topic-private");
        if (privChk) privChk.checked = true;
        if (errEl) errEl.hidden = true;
        renderTopicAttachments();
        renderCrashList();
      });
      row.append(info, sendBtn);
      crashListEl.append(row);
    }
  };

  const loadCrashLogs = async (force = false) => {
    if (crashLoading) return;
    if (!force && crashLoadedForConn) return;
    crashLoading = true;
    crashStatusEl.textContent = "Reading crash logs from iPhone...";
    const r = await api("/api/crash_logs");
    crashLoading = false;
    if (!r.ok || !r.data.ok) {
      crashLogs = [];
      crashLoadedForConn = true;
      crashSourceEl.textContent = "Unavailable";
      crashStatusEl.textContent = (r.data && r.data.error) || "Could not read device logs.";
      crashListEl.replaceChildren();
      return;
    }
    crashLogs = Array.isArray(r.data.logs) ? r.data.logs : [];
    crashLoadedForConn = true;
    crashSourceEl.textContent = r.data.source === "ssh" ? "USB SSH" : "USB AFC";
    crashStatusEl.textContent = `${crashLogs.length} report(s) on device — click Send to attach to chat.`;
    renderCrashList();
  };

  const syncCrashDrawer = (fromTabOpen) => {
    const normalConnected = Boolean(devStatus && devStatus.connected && devStatus.mode === "Normal");
    crashDrawer.hidden = !normalConnected;
    if (!normalConnected) {
      crashLoadedForConn = false;
      crashLogs = [];
      sentCrashPaths.clear();
      return;
    }
    if (activeTab === "messages" && (fromTabOpen || !crashLoadedForConn)) {
      loadCrashLogs(false);
    }
  };

  document.getElementById("crash-refresh-btn").addEventListener("click", () => loadCrashLogs(true));
  document.getElementById("crash-search").addEventListener("input", (e) => {
    crashSearch = e.target.value || "";
    renderCrashList();
  });
  document.querySelectorAll(".crash-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      crashFilter = btn.dataset.crashFilter || "all";
      document.querySelectorAll(".crash-tab").forEach((b) => b.classList.toggle("active", b === btn));
      renderCrashList();
    });
  });

  const renderChat = () => {
    const feed = document.getElementById("msg-stream");
    if (!feed) return;
    feed.replaceChildren();
    if (!chatItems.length) {
      const empty = el("div", "chat-empty");
      empty.append(
        el("strong", "", "No messages yet"),
        el("span", "muted", "Send a bug report, feedback, or question directly to Yigit. Replies appear here in order.")
      );
      feed.append(empty);
      return;
    }
    let lastDay = "";
    for (const it of chatItems) {
      const ts = Number(it.ts || 0);
      const dayS = ts ? dayFmt.format(new Date(ts * 1000)) : "";
      if (dayS && dayS !== lastDay) {
        lastDay = dayS;
        feed.append(el("div", "chat-day", dayS));
      }
      const isDev = it.sender === "dev";
      const row = el("div", `chat-row ${isDev ? "from-dev" : "from-user"}`);
      const stack = el("div", "chat-stack");
      if (isDev) {
        stack.append(el("span", "chat-sender", "Yigit"));
      }
      const bubble = el("div", "chat-bubble");
      const body = el("div", "chat-entry-body");
      appendLinkified(body, it.text);
      bubble.append(body);
      if (it.attachment && it.attachment.name) {
        const isImg = Boolean(it.attachment.is_image) || /\.(png|jpe?g|webp|gif)$/i.test(String(it.attachment.name || ""));
        if (isImg && it.attachment.id) {
          const imgSrc = `/api/my_attachment?id=${encodeURIComponent(String(it.attachment.id))}&token=${encodeURIComponent(TOKEN)}`;
          const imgBtn = el("button", "chat-img-btn");
          imgBtn.type = "button";
          imgBtn.setAttribute("aria-label", `Open image ${it.attachment.name}`);
          const imgEl = el("img", "chat-img-thumb");
          imgEl.src = imgSrc;
          imgEl.alt = it.attachment.name;
          imgEl.loading = "lazy";
          imgBtn.append(imgEl);
          imgBtn.addEventListener("click", () => openLightbox(imgSrc, it.attachment.name));
          bubble.append(imgBtn);
        } else {
          const pill = el("div", "chat-attach-pill mono");
          const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
          icon.setAttribute("viewBox", "0 0 16 16");
          icon.setAttribute("width", "12");
          icon.setAttribute("height", "12");
          icon.setAttribute("fill", "none");
          icon.setAttribute("stroke", "currentColor");
          icon.setAttribute("stroke-width", "1.4");
          icon.setAttribute("aria-hidden", "true");
          const pth = document.createElementNS("http://www.w3.org/2000/svg", "path");
          pth.setAttribute("d", "M4 2.25h5.25L12.5 5.5v8.25a.75.75 0 0 1-.75.75H4a.75.75 0 0 1-.75-.75V3A.75.75 0 0 1 4 2.25Z");
          icon.append(pth);
          pill.append(icon, el("span", "chat-attach-name", `${it.attachment.name} (${fmtSize(it.attachment.size)})`));
          bubble.append(pill);
        }
      }
      stack.append(bubble);
      if (ts) {
        stack.append(el("span", "chat-time mono", timeFmt.format(new Date(ts * 1000))));
      }
      row.append(stack);
      feed.append(row);
    }
    feed.scrollTop = feed.scrollHeight;
  };

  const loadMessages = async (peekOnly = false, silent = false) => {
    const errEl = document.getElementById("msg-error");
    const r = await api("/api/messages", { method: "POST", body: JSON.stringify({ peek: peekOnly }) });
    if (!r.ok || !r.data.ok) {
      if (!peekOnly && !silent) {
        errEl.textContent = r.data.error || "Could not load messages";
        errEl.hidden = false;
      }
      return;
    }
    errEl.hidden = true;
    if (wsStatus) {
      if (r.data.client_id) wsStatus.client_id = r.data.client_id;
      if (r.data.sender_name !== undefined) wsStatus.sender_name = r.data.sender_name;
      updateMsgHeader();
    }
    const badge = document.getElementById("msg-unread-badge");
    const unread = Number(r.data.unread_count || 0);
    if (peekOnly && unread > 0) {
      badge.textContent = String(unread);
      badge.hidden = false;
    } else if (!peekOnly) {
      badge.hidden = true;
      hideMsgToast();
    }
    const nextItems = Array.isArray(r.data.items) ? r.data.items : [];
    const devItems = nextItems.filter((x) => x && x.sender === "dev" && Number(x.msg_id || 0) > 0 && String(x.text || "").trim());
    const latestDev = devItems.length ? devItems[devItems.length - 1] : null;
    if (latestDev) {
      const devKey = `${latestDev.uid || ""}:${latestDev.ts || 0}`;
      if (!devNotifySeeded && unread === 0) {
        devNotifySeeded = true;
        lastNotifiedDevKey = devKey;
        try { localStorage.setItem("yg_last_notified_dev_msg", devKey); } catch {}
      } else if (devKey !== lastNotifiedDevKey && (unread > 0 || activeTab !== "messages" || document.hidden)) {
        devNotifySeeded = true;
        lastNotifiedDevKey = devKey;
        try { localStorage.setItem("yg_last_notified_dev_msg", devKey); } catch {}
        const preview = String(latestDev.text || "").trim().replace(/\s+/g, " ").slice(0, 180);
        if (preview && activeTab !== "messages") {
          showMsgToast(preview);
        }
      }
    }
    if (!peekOnly) {
      const sig = nextItems.map((x) => `${x.uid || ""}:${x.ts || 0}:${(x.text || "").length}:${x.attachment ? x.attachment.id : ""}`).join("|");
      if (!silent || sig !== lastChatSig) {
        lastChatSig = sig;
        chatItems = nextItems;
        renderChat();
      }
    }
  };

  const broadcastToast = document.getElementById("broadcast-toast");
  const broadcastToastTitle = document.getElementById("broadcast-toast-title");
  const broadcastToastText = document.getElementById("broadcast-toast-text");
  let activeBroadcastNotif = null;
  let broadcastListCache = [];
  let dismissedBroadcastIds = new Set();
  try {
    const rawD = JSON.parse(localStorage.getItem("yg_dismissed_broadcast_ids") || "[]");
    if (Array.isArray(rawD)) dismissedBroadcastIds = new Set(rawD.map(Number));
  } catch {}

  const renderBroadcastToast = (list) => {
    if (!broadcastToast) return;
    broadcastListCache = Array.isArray(list) ? list : [];
    const next = broadcastListCache.find((n) => n && Number(n.id) > 0 && !dismissedBroadcastIds.has(Number(n.id)));
    activeBroadcastNotif = next || null;
    if (!next) {
      broadcastToast.hidden = true;
      return;
    }
    if (broadcastToastTitle) {
      const t = String(next.title || "").trim();
      broadcastToastTitle.textContent = t;
      broadcastToastTitle.hidden = !t;
    }
    if (broadcastToastText) broadcastToastText.textContent = next.body || "";
    broadcastToast.hidden = false;
  };

  document.getElementById("broadcast-toast-dismiss")?.addEventListener("click", () => {
    if (activeBroadcastNotif && Number(activeBroadcastNotif.id) > 0) {
      dismissedBroadcastIds.add(Number(activeBroadcastNotif.id));
      const arr = [...dismissedBroadcastIds].slice(-100);
      try {
        localStorage.setItem("yg_dismissed_broadcast_ids", JSON.stringify(arr));
      } catch {}
      saveUiPrefs({ dismissed_broadcast_ids: arr });
    }
    renderBroadcastToast(broadcastListCache);
  });

  const loadBroadcastNotifications = async () => {
    const dev = devStatus || {};
    const tgt = effectiveTarget();
    const board = dev.board || (tgt === "d111_ios18" || tgt === "d111_ios26" ? "D111AP" : tgt === "d101_ios18" || tgt === "d101_ios26" ? "D101AP" : tgt === "d11_ios18" || tgt === "d11_ios26" ? "D11AP" : tgt === "d10_ios18" || tgt === "d10_ios26" ? "D10AP" : tgt === "n66_ios16" ? "N66AP" : "N71AP");
    const r = await api("/api/notifications", {
      method: "POST",
      body: JSON.stringify({
        board,
        product_type: dev.product || "",
        ios_version: dev.ios_version || "",
      }),
    });
    if (!r.ok || !r.data || !r.data.ok) return;
    const list = Array.isArray(r.data.notifications) ? r.data.notifications : [];
    renderBroadcastToast(list);
  };

  const msgToast = document.getElementById("msg-toast");
  const msgToastText = document.getElementById("msg-toast-text");
  const hideMsgToast = () => {
    if (msgToast) msgToast.hidden = true;
  };
  const showMsgToast = (text) => {
    if (!msgToast) return;
    if (msgToastText) msgToastText.textContent = text;
    msgToast.hidden = false;
  };
  document.getElementById("msg-toast-open")?.addEventListener("click", () => {
    hideMsgToast();
    switchTab("messages");
  });
  document.getElementById("msg-toast-dismiss")?.addEventListener("click", hideMsgToast);

  const topicForm = document.getElementById("topic-form");
  const topicTitle = document.getElementById("topic-title");
  const topicCategory = document.getElementById("topic-category");
  const topicDevice = document.getElementById("topic-device");
  const topicBody = document.getElementById("topic-body");
  const topicPrivate = document.getElementById("topic-private");
  const topicFileInput = document.getElementById("topic-file-input");
  const topicAttachFileBtn = document.getElementById("topic-attach-file-btn");
  const topicAttachLogBtn = document.getElementById("topic-attach-log-btn");
  const topicAttachList = document.getElementById("topic-attach-list");
  const topicSubmitBtn = document.getElementById("topic-submit-btn");
  const topicListEl = document.getElementById("topic-list");
  const topicListCountEl = document.getElementById("topic-list-count");
  const topicSuccessEl = document.getElementById("topic-success");
  const msgErrEl = document.getElementById("msg-error");

  const prefillTopicDevice = () => {
    if (!topicDevice || topicDevice.value) return;
    const t = effectiveTarget();
    if (t.startsWith("n66")) topicDevice.value = "iPhone 6s Plus";
    else if (t.startsWith("n71")) topicDevice.value = "iPhone 6s";
    else if (t.startsWith("d111") || t.startsWith("d11_")) topicDevice.value = "iPhone 7 Plus";
    else if (t.startsWith("d101") || t.startsWith("d10_")) topicDevice.value = "iPhone 7";
  };

  const renderTopicAttachments = () => {
    if (!topicAttachList) return;
    topicAttachList.replaceChildren();
    if (!topicFiles.length) {
      topicAttachList.hidden = true;
      return;
    }
    topicAttachList.hidden = false;
    topicFiles.forEach((f, idx) => {
      const chip = el("span", "topic-attach-item mono");
      chip.append(document.createTextNode(`${f.name} (${fmtSize(f.size || 0)})`));
      const rm = el("button", "topic-attach-rm", "×");
      rm.type = "button";
      rm.setAttribute("aria-label", `Remove ${f.name}`);
      rm.addEventListener("click", () => {
        topicFiles.splice(idx, 1);
        renderTopicAttachments();
        if (f.kind === "crash") renderCrashList();
      });
      chip.append(rm);
      topicAttachList.append(chip);
    });
  };

  const attachConsoleLogToTopic = () => {
    const txt = getAllConsoleText().trim();
    if (!txt) {
      if (msgErrEl) { msgErrEl.textContent = "Console log is empty. Run a command first."; msgErrEl.hidden = false; }
      return;
    }
    const existing = topicFiles.findIndex((f) => f.kind === "log");
    const entry = { kind: "log", name: "yigitzra1n-log.txt", size: new TextEncoder().encode(txt).length, text: txt };
    if (existing >= 0) {
      topicFiles[existing] = entry;
    } else if (topicFiles.length >= 5) {
      if (msgErrEl) { msgErrEl.textContent = "You can attach up to 5 files per topic."; msgErrEl.hidden = false; }
      return;
    } else {
      topicFiles.push(entry);
    }
    if (topicPrivate) topicPrivate.checked = true;
    if (msgErrEl) msgErrEl.hidden = true;
    renderTopicAttachments();
  };

  const addLocalTopicFiles = (fileList) => {
    const files = Array.from(fileList || []);
    for (const file of files) {
      if (topicFiles.length >= 5) {
        if (msgErrEl) { msgErrEl.textContent = "You can attach up to 5 files per topic."; msgErrEl.hidden = false; }
        break;
      }
      if (file.size > 5 * 1024 * 1024) {
        if (msgErrEl) { msgErrEl.textContent = `${file.name} exceeds the 5 MB limit.`; msgErrEl.hidden = false; }
        continue;
      }
      const reader = new FileReader();
      reader.onload = () => {
        if (topicFiles.length >= 5) return;
        topicFiles.push({
          kind: "file",
          name: file.name,
          size: file.size,
          data_b64: String(reader.result || ""),
        });
        renderTopicAttachments();
      };
      reader.readAsDataURL(file);
    }
    if (topicFileInput) topicFileInput.value = "";
  };

  const renderTopicList = () => {
    if (!topicListEl) return;
    topicListEl.replaceChildren();
    if (topicListCountEl) topicListCountEl.textContent = `${topicListData.length}`;
    if (!topicListData.length) {
      topicListEl.append(el("div", "muted topic-empty", "No forum topics yet."));
      return;
    }
    for (const t of topicListData) {
      const btn = el("button", "topic-item");
      btn.type = "button";
      const top = el("div", "topic-item-top");
      top.append(el("span", "topic-item-title", t.title || `Topic #${t.topic_id}`));
      if (t.private) top.append(el("span", "topic-item-priv", "Private"));
      const dt = t.updated ? shortDtFmt.format(new Date(t.updated)) : "";
      const metaParts = [t.category || "bug"];
      if (t.device) metaParts.push(t.device);
      metaParts.push(`${Number(t.reply_count || 0)} replies`);
      if (dt) metaParts.push(dt);
      btn.append(top, el("div", "topic-item-meta mono", metaParts.join(" · ")));
      btn.addEventListener("click", () => {
        if (t.url) api("/api/open_forum_home", { method: "POST", body: JSON.stringify({ url: t.url }) });
      });
      topicListEl.append(btn);
    }
  };

  const loadForumTopics = async (silent = false) => {
    if (!topicListEl) return;
    if (!silent && !topicListData.length) {
      topicListEl.replaceChildren(el("div", "muted topic-empty", "Loading topics..."));
    }
    const r = await api("/api/forum_topics?visibility=all&limit=50");
    if (!r.ok || !r.data || !r.data.ok) {
      if (!silent && msgErrEl) {
        msgErrEl.textContent = (r.data && (r.data.message || r.data.error)) || "Could not load forum topics.";
        msgErrEl.hidden = false;
      }
      if (!topicListData.length) {
        topicListEl.replaceChildren(el("div", "muted topic-empty", "Could not reach yigitzra1n.com/forum."));
      }
      return;
    }
    topicListData = Array.isArray(r.data.topics) ? r.data.topics : [];
    renderTopicList();
  };

  topicAttachFileBtn?.addEventListener("click", () => topicFileInput?.click());
  topicFileInput?.addEventListener("change", () => addLocalTopicFiles(topicFileInput.files));
  topicAttachLogBtn?.addEventListener("click", attachConsoleLogToTopic);
  document.getElementById("con-send-log-btn")?.addEventListener("click", () => {
    switchTab("messages");
    attachConsoleLogToTopic();
  });
  document.getElementById("btn-open-telegram")?.addEventListener("click", () => {
    api("/api/open_forum_home", { method: "POST", body: JSON.stringify({ url: "https://t.me/ygtxzra1n" }) });
  });
  document.getElementById("btn-moved-to-support")?.addEventListener("click", () => switchTab("messages"));
  document.getElementById("btn-moved-telegram")?.addEventListener("click", () => {
    api("/api/open_forum_home", { method: "POST", body: JSON.stringify({ url: "https://t.me/ygtxzra1n" }) });
  });
  document.getElementById("msg-refresh-btn")?.addEventListener("click", () => loadForumTopics(false));

  topicForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = (topicTitle?.value || "").trim();
    const body = (topicBody?.value || "").trim();
    if (title.length < 6) {
      if (msgErrEl) { msgErrEl.textContent = "Title must be at least 6 characters."; msgErrEl.hidden = false; }
      return;
    }
    if (body.length < 10) {
      if (msgErrEl) { msgErrEl.textContent = "Description must be at least 10 characters."; msgErrEl.hidden = false; }
      return;
    }
    if (msgErrEl) msgErrEl.hidden = true;
    if (topicSuccessEl) topicSuccessEl.hidden = true;
    if (topicSubmitBtn) { topicSubmitBtn.disabled = true; topicSubmitBtn.textContent = "Posting..."; }

    const files = topicFiles.filter((f) => f.kind === "file").map((f) => ({ name: f.name, data_b64: f.data_b64 }));
    const logItem = topicFiles.find((f) => f.kind === "log");
    const crashLogs = topicFiles.filter((f) => f.kind === "crash").map((f) => ({ source: f.source, path: f.path }));

    const r = await api("/api/forum_topic_create", {
      method: "POST",
      body: JSON.stringify({
        title,
        body,
        category: topicCategory?.value || "bug",
        device: topicDevice?.value || "",
        private: Boolean(topicPrivate?.checked),
        files,
        log_text: logItem ? logItem.text : "",
        crash_logs: crashLogs,
      }),
    });
    if (topicSubmitBtn) { topicSubmitBtn.disabled = false; topicSubmitBtn.textContent = "Post Topic"; }

    if (!r.ok || !r.data || !r.data.ok) {
      if (msgErrEl) {
        msgErrEl.textContent = (r.data && (r.data.message || r.data.error)) || `Failed to post topic (HTTP ${r.status}).`;
        msgErrEl.hidden = false;
      }
      return;
    }

    if (topicTitle) topicTitle.value = "";
    if (topicBody) topicBody.value = "";
    topicFiles = [];
    renderTopicAttachments();
    renderCrashList();
    if (topicSuccessEl) {
      topicSuccessEl.replaceChildren(document.createTextNode(`Topic #${r.data.topic_id} posted${r.data.private ? " (Private)" : ""}. `));
      if (r.data.url) {
        const openBtn = el("button", "link-btn", "Open in browser ↗");
        openBtn.type = "button";
        openBtn.addEventListener("click", () => {
          api("/api/open_forum_home", { method: "POST", body: JSON.stringify({ url: r.data.url }) });
        });
        topicSuccessEl.append(openBtn);
      }
      topicSuccessEl.hidden = false;
    }
    await loadForumTopics(true);
  });

  const askDlg = document.getElementById("askpass-dialog");
  const askInput = document.getElementById("askpass-input");
  document.getElementById("askpass-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pw = askInput.value;
    askInput.value = "";
    askDlg.close();
    await api("/api/askpass_submit", { method: "POST", body: JSON.stringify({ password: pw }) });
  });
  document.getElementById("askpass-cancel").addEventListener("click", async () => {
    askInput.value = "";
    askDlg.close();
    await api("/api/askpass_submit", { method: "POST", body: JSON.stringify({ cancelled: true }) });
  });
  askDlg.addEventListener("cancel", async (e) => {
    e.preventDefault();
    askInput.value = "";
    askDlg.close();
    await api("/api/askpass_submit", { method: "POST", body: JSON.stringify({ cancelled: true }) });
  });

  const dlBarEl = document.getElementById("dl-progress-bar");
  const dlStepEl = document.getElementById("dl-progress-step");
  const dlLabelEl = document.getElementById("dl-progress-label");
  const dlDetailEl = document.getElementById("dl-progress-detail");
  const dlPctEl = document.getElementById("dl-progress-pct");
  const dlFillEl = document.getElementById("dl-progress-fill");

  let clientDlLabelHint = "Working...";
  let clientStepTag = "";
  let clientStepLabel = "";
  const parseLogLineForProgress = (line) => {
    const s = String(line || "").trim();
    if (!s) return;
    const sm = /^\[(\d+)\/(\d+)\]\s+(.+?)(?:\.\.\.|$)/.exec(s);
    if (sm) {
      const cur = Number(sm[1]) || 0;
      const tot = Number(sm[2]) || 0;
      if (tot > 0 && cur > 0 && cur <= tot) {
        clientStepTag = `${cur}/${tot}`;
        clientStepLabel = sm[3].trim().replace(/\.+$/, "");
        const stepPct = Math.max(0, Math.min(99, Math.round(((cur - 1) / tot) * 100)));
        renderDownloadProgress({
          active: true,
          step: clientStepTag,
          label: clientStepLabel,
          percent: stepPct,
          detail: "",
          speed: "",
        });
      }
      return;
    }
    const ym = /^\[YGR\d*\]\s+([^:]+):\s+([0-9]+(?:\.[0-9]+)?)%\s*(?:\(([^)]+)\))?/.exec(s);
    if (ym) {
      const fname = ym[1].trim();
      const pct = Math.max(0, Math.min(100, Number(ym[2]) || 0));
      const detail = (ym[3] || "").trim();
      renderDownloadProgress({
        active: true,
        step: clientStepTag,
        label: clientStepLabel ? `${clientStepLabel} · ${fname}` : fname,
        percent: pct,
        detail,
        speed: "",
      });
      return;
    }
    const hm = /^(?:\[\*\]\s*Downloading\s+|GET\s+|\[GET\]\s+)(.+?)(?:\.\.\.|$)/.exec(s);
    if (hm) {
      clientDlLabelHint = hm[1].trim().replace(/\.$/, "");
      return;
    }
    const dm = /^\[DL\]\s+(.+?)\s*\|\s*([0-9]+(?:\.[0-9]+)?)%\s*\|\s*(.+?)\s*\|\s*(.+?)\s*$/.exec(s);
    if (dm) {
      const pct = Math.max(0, Math.min(100, Number(dm[2]) || 0));
      const spd = dm[4].trim();
      const done = spd.toLowerCase() === "done" || pct >= 100;
      renderDownloadProgress({
        active: !done,
        step: clientStepTag,
        label: dm[1].trim(),
        percent: pct,
        detail: dm[3].trim(),
        speed: done ? "" : spd,
      });
      return;
    }
    const cm = /^[#O=\-\s]*([0-9]{1,3}(?:\.[0-9]+)?)%\s*$/.exec(s);
    if (cm) {
      const pct = Math.max(0, Math.min(100, Number(cm[1]) || 0));
      renderDownloadProgress({
        active: pct < 100,
        step: clientStepTag,
        label: clientDlLabelHint,
        percent: pct,
        detail: "",
        speed: "",
      });
    }
  };

  const renderDownloadProgress = (prog) => {
    if (!dlBarEl) return;
    if (!prog || !prog.active) {
      dlBarEl.hidden = true;
      clientStepTag = "";
      clientStepLabel = "";
      return;
    }
    const pct = Math.max(0, Math.min(100, Number(prog.percent) || 0));
    const stepStr = String(prog.step || "").trim();
    if (dlStepEl) {
      if (stepStr) {
        dlStepEl.textContent = `Step ${stepStr}`;
        dlStepEl.hidden = false;
      } else {
        dlStepEl.hidden = true;
      }
    }
    if (dlLabelEl) dlLabelEl.textContent = String(prog.label || "Working...");
    if (dlDetailEl) {
      const parts = [];
      if (prog.detail) parts.push(String(prog.detail));
      if (prog.speed) parts.push(String(prog.speed));
      dlDetailEl.textContent = parts.join(" · ");
    }
    const pctLabel = Number.isInteger(pct) ? `${pct}%` : `${pct.toFixed(1)}%`;
    if (dlPctEl) dlPctEl.textContent = pctLabel;
    if (dlFillEl) dlFillEl.style.width = `${pct.toFixed(1)}%`;
    dlBarEl.hidden = false;
  };

  const connectStream = () => {
    const es = new EventSource(`/api/stream?token=${encodeURIComponent(TOKEN)}`);
    es.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === "sync") {
        if (msg.device) applyDeviceSnapshot(msg.device);
        renderDownloadProgress(msg.progress || null);
        if (Array.isArray(msg.entries)) {
          activeRunId = msg.run_id || activeRunId;
          logLines = msg.entries.slice(-1500).map(normalizeEntry);
          liveLine = typeof msg.live === "string" ? msg.live : null;
          renderConsole();
        } else if (Array.isArray(msg.lines)) {
          activeRunId = msg.run_id || activeRunId;
          logLines = msg.lines.slice(-1500).map(normalizeEntry);
          liveLine = typeof msg.live === "string" ? msg.live : null;
          renderConsole();
        }
      } else if (msg.type === "device") {
        if (msg.device) applyDeviceSnapshot(msg.device);
      } else if (msg.type === "progress") {
        renderDownloadProgress(msg);
      } else if (msg.type === "log") {
        const isErr = Boolean(msg.is_err);
        if (msg.partial) {
          liveLine = msg.line;
        } else if (msg.replace && logLines.length > 0) {
          logLines[logLines.length - 1] = { text: msg.line, isErr };
        } else {
          liveLine = null;
          logLines.push({ text: msg.line, isErr });
          if (logLines.length > 1500) logLines = logLines.slice(-1000);
        }
        renderConsole();
        try { parseScriptLineForDfu(msg.line); } catch {}
        try { parseScriptLineForCable(msg.line); } catch {}
        if (!isErr) {
          try { parseLogLineForProgress(msg.line); } catch {}
        }
      } else if (msg.type === "started") {
        hideCableBanner();
        renderDownloadProgress(null);
        scriptWaitingDfu = false;
        scriptInDfuCountdown = false;
        stopManualDfu();
        if (msg.run_id && msg.run_id !== activeRunId) {
          activeRunId = msg.run_id;
          logLines = msg.banner ? [{ text: msg.banner, isErr: false }] : [];
          liveLine = null;
          consoleFollow = true;
          renderConsole();
        }
        runningCmd = msg.command;
        document.getElementById("con-status").textContent = `Running: yigitzra1n ${runningCmd}`;
        dfuSyncState.textContent = `Attached: yigitzra1n ${runningCmd}`;
        setLogExpanded(true);
        syncRunUI();
      } else if (msg.type === "finished") {
        renderDownloadProgress(null);
        if (liveLine !== null && liveLine !== "") {
          logLines.push({ text: liveLine, isErr: false });
        }
        liveLine = null;
        renderConsole();
        stopManualDfu();
        runningCmd = "";
        scriptWaitingDfu = false;
        scriptInDfuCountdown = false;
        const wasStopped = Boolean(msg.stopped || Number(msg.exit_code) === 130 || Number(msg.exit_code) === -2);
        if (wasStopped || Number(msg.exit_code) === 0) {
          hideCableBanner();
        } else {
          clearCableHintTimer();
        }
        document.getElementById("con-status").textContent = wasStopped
          ? `Stopped: ${msg.command}`
          : (Number(msg.exit_code) === 0 ? `Finished: ${msg.command}` : `Failed: ${msg.command} (error reported)`);
        if (msg.command === "patch" && Number(msg.exit_code) === 0) {
          const allText = getAllConsoleText();
          const noChanges = /Updated 0 patch\(es\)/i.test(allText) || /already up to date/i.test(allText);
          if (!noChanges) {
            document.getElementById("con-status").textContent = "Finished: patch — Reboot device (Power off -> DFU -> Boot) to apply";
            const rebootDlg = document.getElementById("reboot-dialog");
            if (rebootDlg && typeof rebootDlg.showModal === "function" && !rebootDlg.open) {
              rebootDlg.returnValue = "";
              rebootDlg.showModal();
            }
          }
        }
        dfuSyncState.textContent = "Manual mode";
        dfuStartBtn.disabled = false;
        dfuStartBtn.textContent = "Start Guided DFU";
        syncRunUI();
        refreshStatus();
        refreshDevice();
      } else if (msg.type === "askpass") {
        document.getElementById("askpass-prompt").textContent = msg.prompt || "Administrator password required:";
        askInput.value = "";
        if (!askDlg.open) askDlg.showModal();
        askInput.focus();
      } else if (msg.type === "updated") {
        document.getElementById("con-status").textContent = `Updated to v${msg.version || "latest"}`;
        if (!runningCmd) {
          setTimeout(() => { window.location.reload(); }, 900);
        }
      }
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectStream, 1500);
    };
  };

  let forumOpening = false;
  let forumLoadingStatus = false;
  let forumKnownHomeUrl = "";

  const setForumError = (msg) => {
    const fErr = document.getElementById("forum-error");
    const msgErr = document.getElementById("msg-error");
    if (fErr) {
      fErr.textContent = msg || "";
      fErr.hidden = !msg;
    }
    if (activeTab === "messages" && msgErr) {
      msgErr.textContent = msg || "";
      msgErr.hidden = !msg;
    }
  };

  const setForumSuccess = (msg) => {
    const fOk = document.getElementById("forum-success");
    if (fOk) {
      fOk.textContent = msg || "";
      fOk.hidden = !msg;
    }
  };

  const renderForumMode = (mode, stateLabel) => {
    const claimCard = document.getElementById("forum-claim-card");
    const linkedCard = document.getElementById("forum-linked-card");
    const fallbackCard = document.getElementById("forum-fallback-card");
    const stateEl = document.getElementById("forum-account-state");
    if (claimCard) claimCard.hidden = mode !== "claim";
    if (linkedCard) linkedCard.hidden = mode !== "login";
    if (fallbackCard) fallbackCard.hidden = mode === "claim" || mode === "login";
    if (stateEl && stateLabel) stateEl.textContent = stateLabel;
  };

  const loadForumStatus = async () => {
    if (forumLoadingStatus) return;
    forumLoadingStatus = true;
    if (wsStatus && wsStatus.client_id) renderClientIds(wsStatus.client_id);
    const stateEl = document.getElementById("forum-account-state");
    if (stateEl) stateEl.textContent = "Checking account status...";
    setForumError("");
    try {
      const r = await api("/api/forum_status", { method: "POST", body: JSON.stringify({}) });
      if (!r.ok || !r.data || !r.data.ok) {
        const emsg = (r.data && (r.data.message || r.data.error)) || "Could not check forum status.";
        setForumError(emsg);
        renderForumMode("unknown", "Status unavailable");
      } else {
        if (r.data.client_id) renderClientIds(r.data.client_id);
        if (r.data.forum_url) forumKnownHomeUrl = r.data.forum_url;
        if (r.data.mode === "claim") {
          renderForumMode("claim", "No account yet");
        } else if (r.data.mode === "login") {
          renderForumMode("login", "Account linked");
        } else {
          renderForumMode("unknown", "Ready");
        }
      }
    } catch {
      setForumError("Could not reach the forum server. Please try again.");
      renderForumMode("unknown", "Offline");
    } finally {
      forumLoadingStatus = false;
    }
  };

  const openInForum = async (triggerBtn) => {
    if (forumOpening) return;
    forumOpening = true;
    const origText = triggerBtn ? triggerBtn.textContent : "";
    const btns = [
      document.getElementById("btn-open-forum-msg"),
      document.getElementById("btn-forum-open-claim"),
      document.getElementById("btn-forum-open-portal"),
      document.getElementById("btn-forum-open-fallback"),
    ].filter(Boolean);
    btns.forEach((b) => { b.disabled = true; });
    if (triggerBtn) triggerBtn.textContent = "Opening...";
    setForumError("");
    try {
      const r = await api("/api/forum_claim_link", { method: "POST", body: JSON.stringify({ open_browser: true }) });
      if (!r.ok || !r.data || !r.data.ok) {
        const emsg = (r.data && (r.data.message || r.data.error)) || "Could not open forum link. Please try again.";
        setForumError(emsg);
      }
    } catch {
      setForumError("Could not reach the forum server. Please try again.");
    } finally {
      forumOpening = false;
      btns.forEach((b) => { b.disabled = false; });
      if (triggerBtn && origText) triggerBtn.textContent = origText;
    }
  };

  const openSite = async () => {
    try {
      await api("/api/open_site", { method: "POST", body: JSON.stringify({}) });
    } catch {}
  };

  const openGuide = async () => {
    try {
      await api("/api/open_guide", { method: "POST", body: JSON.stringify({}) });
    } catch {}
  };

  const openForumHome = async () => {
    try {
      await api("/api/open_forum_home", { method: "POST", body: JSON.stringify({ url: forumKnownHomeUrl }) });
    } catch {}
  };

  document.getElementById("btn-open-site")?.addEventListener("click", openSite);
  document.getElementById("nav-guide-btn")?.addEventListener("click", openGuide);
  document.getElementById("btn-forum-guide")?.addEventListener("click", openGuide);
  document.getElementById("btn-forum-browse")?.addEventListener("click", openForumHome);
  document.getElementById("btn-forum-refresh")?.addEventListener("click", loadForumStatus);
  document.getElementById("btn-open-forum-msg")?.addEventListener("click", (e) => openInForum(e.currentTarget));
  document.getElementById("btn-forum-open-claim")?.addEventListener("click", (e) => openInForum(e.currentTarget));
  document.getElementById("btn-forum-open-portal")?.addEventListener("click", (e) => openInForum(e.currentTarget));
  document.getElementById("btn-forum-open-fallback")?.addEventListener("click", (e) => openInForum(e.currentTarget));

  document.getElementById("forum-signup-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const createBtn = document.getElementById("btn-forum-create");
    const uEl = document.getElementById("forum-username");
    const p1El = document.getElementById("forum-pass1");
    const p2El = document.getElementById("forum-pass2");
    if (!uEl || !p1El || !p2El) return;
    setForumError("");
    setForumSuccess("");
    if (p1El.value !== p2El.value) {
      setForumError("Passwords do not match.");
      return;
    }
    if (createBtn) { createBtn.disabled = true; createBtn.textContent = "Creating..."; }
    try {
      const r = await api("/api/forum_create_account", {
        method: "POST",
        body: JSON.stringify({
          username: uEl.value.trim(),
          password1: p1El.value,
          password2: p2El.value,
        }),
      });
      if (!r.ok || !r.data || !r.data.ok) {
        const emsg = (r.data && (r.data.message || r.data.error)) || "Could not create forum account.";
        setForumError(emsg);
        if (r.data && r.data.mode === "login") {
          renderForumMode("login", "Account linked");
        }
      } else {
        p1El.value = "";
        p2El.value = "";
        if (r.data.forum_url) forumKnownHomeUrl = r.data.forum_url;
        setForumSuccess(`Account "${r.data.username}" created and linked to your yigitzra1n ID.`);
        renderForumMode("login", "Account linked");
      }
    } catch {
      setForumError("Could not reach the forum server. Please try again.");
    } finally {
      if (createBtn) { createBtn.disabled = false; createBtn.textContent = "Create Forum Account"; }
    }
  });

  const ios26BetaClose = document.getElementById("ios26-beta-close");
  if (ios26BetaClose) {
    ios26BetaClose.addEventListener("click", () => {
      ios26BetaDismissed = true;
      const b = document.getElementById("ios26-beta-banner");
      if (b) b.hidden = true;
    });
  }

  const whatsNewDlg = document.getElementById("whats-new-dialog");
  const appVerBtn = document.getElementById("app-ver");
  const WHATS_NEW_KEY = "ygr_whats_new_seen_v7.5.6";
  let serverGuiPrefsApplied = false;
  const markWhatsNewSeen = () => {
    try { localStorage.setItem(WHATS_NEW_KEY, "1"); } catch {}
    saveUiPrefs({ whats_new_seen: WHATS_NEW_KEY });
  };
  if (whatsNewDlg) {
    whatsNewDlg.addEventListener("close", markWhatsNewSeen);
    if (appVerBtn) {
      appVerBtn.addEventListener("click", () => {
        if (!whatsNewDlg.open) whatsNewDlg.showModal();
      });
    }
  }
  const applyServerGuiPrefs = (prefs) => {
    if (serverGuiPrefsApplied) return;
    serverGuiPrefsApplied = true;
    const p = (prefs && typeof prefs === "object") ? prefs : {};
    if (p.theme === "light" || p.theme === "dark") {
      isLight = p.theme === "light";
      applyTheme();
    }
    if (Array.isArray(p.dismissed_broadcast_ids) && p.dismissed_broadcast_ids.length) {
      for (const id of p.dismissed_broadcast_ids) {
        if (Number(id) > 0) dismissedBroadcastIds.add(Number(id));
      }
      renderBroadcastToast(broadcastListCache);
    }
    let seenLocal = false;
    try { seenLocal = localStorage.getItem(WHATS_NEW_KEY) === "1"; } catch {}
    const seenDisk = p.whats_new_seen === WHATS_NEW_KEY;
    if (!seenLocal && !seenDisk && whatsNewDlg && typeof whatsNewDlg.showModal === "function") {
      setTimeout(() => {
        if (!document.querySelector("dialog[open]")) whatsNewDlg.showModal();
      }, 120);
    }
  };

  refreshStatus();
  refreshDevice();
  prefillTopicDevice();
  loadBroadcastNotifications();
  connectStream();
  setInterval(refreshDevice, 5000);
  setInterval(loadBroadcastNotifications, 45000);
})();
