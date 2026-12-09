(() => {
  "use strict";

  const STORAGE_KEY = "roteiro_studio_api_key";
  const THEME_STORAGE_KEY = "roteiro_studio_theme";

  const STATUS_LABELS = {
    draft: "Rascunho",
    approved: "Aprovado",
    recorded: "Gravado",
    rejected: "Rejeitado",
  };

  const INTENT_LABELS = {
    tecnico: "Técnico",
    historia: "História",
    cta: "CTA",
  };

  const state = {
    apiKey: localStorage.getItem(STORAGE_KEY) || "",
    activeView: "roteiros",
    batches: [],
    scripts: [],
    selectedScriptId: null,
    filters: { date: "", status: "", intent: "", q: "" },
    profile: null,
    examples: [],
    jobs: [],
    pollingJobId: null,
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function showToast(message, type = "info") {
    const region = $("toast-region");
    const el = document.createElement("div");
    el.className = `toast ${type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""}`;
    el.textContent = message;
    region.appendChild(el);
    window.setTimeout(() => el.remove(), 3800);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }

  async function apiFetch(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (state.apiKey) headers["X-API-Key"] = state.apiKey;
    if (options.body && typeof options.body === "object") {
      headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(path, {
      ...options,
      headers,
      body: options.body && typeof options.body === "object" ? JSON.stringify(options.body) : options.body,
    });

    if (resp.status === 401) {
      openAuthGate("Chave X-API-Key inválida ou ausente.");
      throw new Error("Não autorizado (401)");
    }
    if (resp.status === 204) return null;

    const ctype = resp.headers.get("Content-Type") || "";
    const data = ctype.includes("application/json") ? await resp.json() : await resp.text();
    if (!resp.ok) {
      const msg = (data && data.error && data.error.message) || `Erro HTTP ${resp.status}`;
      throw new Error(msg);
    }
    return data;
  }

  function openAuthGate(errorMsg = "") {
    $("auth-gate").classList.remove("is-hidden");
    $("main-workspace").classList.add("is-hidden");
    const errEl = $("auth-error");
    if (errorMsg) {
      errEl.textContent = errorMsg;
      errEl.classList.remove("is-hidden");
    } else {
      errEl.classList.add("is-hidden");
    }
    $("input-api-key").value = state.apiKey;
    $("input-api-key").focus();
  }

  function closeAuthGate() {
    $("auth-gate").classList.add("is-hidden");
    $("main-workspace").classList.remove("is-hidden");
    $("auth-error").classList.add("is-hidden");
  }

  function applyTheme(theme) {
    const normalized = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", normalized);
    localStorage.setItem(THEME_STORAGE_KEY, normalized);
    const btn = $("btn-theme-toggle");
    if (btn) {
      btn.setAttribute("aria-pressed", normalized === "dark" ? "true" : "false");
      btn.title = normalized === "dark" ? "Mudar para tema claro" : "Mudar para tema escuro";
    }
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(current === "dark" ? "light" : "dark");
  }

  // --- Navigation ---
  function switchView(viewName) {
    state.activeView = viewName;
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      const active = btn.dataset.view === viewName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    ["roteiros", "estilo", "jobs"].forEach((name) => {
      $(`view-${name}`).classList.toggle("is-hidden", name !== viewName);
    });
    if (viewName === "jobs") refreshJobs();
  }

  // --- Data Loaders ---
  async function loadAllData() {
    try {
      await Promise.all([loadProfile(), loadExamples(), loadBatches(), loadScripts(), refreshJobs()]);
      closeAuthGate();
    } catch (err) {
      if (!String(err.message).includes("401")) {
        showToast(err.message, "error");
      }
    }
  }

  async function loadProfile() {
    const res = await apiFetch("/api/v1/style-profile");
    state.profile = res.data;
    $("prof-client").value = state.profile.client_name;
    $("prof-cta").value = state.profile.default_cta;
    $("prof-niche").value = state.profile.niche_context;
    $("prof-manual").value = state.profile.manual_markdown;
    $("manual-updated-at").textContent = `Atualizado em ${state.profile.updated_at} · ${state.profile.examples_count || 0} exemplos`;
  }

  async function loadExamples() {
    const res = await apiFetch("/api/v1/style-examples?per_page=100");
    state.examples = res.data || [];
    $("nav-count-examples").textContent = String(state.examples.length);
    renderExamples();
  }

  async function loadBatches() {
    const res = await apiFetch("/api/v1/batches?per_page=50");
    state.batches = res.data || [];
    const sel = $("filter-date");
    const prev = state.filters.date;
    sel.textContent = "";
    sel.appendChild(el("option", "", "Todas as datas")).value = "";
    state.batches.forEach((b) => {
      const opt = el("option", "", `${b.date} (${b.total} roteiros · ${b.approved} aprov.)`);
      opt.value = b.date;
      sel.appendChild(opt);
    });
    if (prev && state.batches.some((b) => b.date === prev)) {
      sel.value = prev;
    } else if (!prev && state.batches.length > 0 && !state.filters.q) {
      state.filters.date = state.batches[0].date;
      sel.value = state.filters.date;
    }
  }

  async function loadScripts() {
    const params = new URLSearchParams({ per_page: "100" });
    if (state.filters.date) params.set("date", state.filters.date);
    if (state.filters.status) params.set("status", state.filters.status);
    if (state.filters.intent) params.set("intent", state.filters.intent);
    if (state.filters.q) params.set("q", state.filters.q);

    const res = await apiFetch(`/api/v1/scripts?${params.toString()}`);
    state.scripts = res.data || [];
    $("nav-count-scripts").textContent = String(res.meta ? res.meta.total : state.scripts.length);
    renderKpis();
    renderScriptList();

    if (state.selectedScriptId && state.scripts.some((s) => s.id === state.selectedScriptId)) {
      selectScript(state.selectedScriptId);
    } else if (state.scripts.length > 0) {
      selectScript(state.scripts[0].id);
    } else {
      state.selectedScriptId = null;
      renderEditor(null);
    }
  }

  async function refreshJobs() {
    const res = await apiFetch("/api/v1/jobs?per_page=30");
    state.jobs = res.data || [];
    const activeCount = state.jobs.filter((j) => j.status === "queued" || j.status === "running").length;
    $("nav-count-jobs").textContent = String(activeCount || state.jobs.length);
    renderJobs();
  }

  // --- Rendering ---
  function renderKpis() {
    const counts = { draft: 0, approved: 0, recorded: 0 };
    state.scripts.forEach((s) => {
      if (counts[s.status] !== undefined) counts[s.status] += 1;
    });
    $("kpi-total").textContent = String(state.scripts.length);
    $("kpi-draft").textContent = String(counts.draft);
    $("kpi-approved").textContent = String(counts.approved);
    $("kpi-recorded").textContent = String(counts.recorded);
  }

  function renderScriptList() {
    const container = $("script-list");
    container.textContent = "";
    if (state.scripts.length === 0) {
      const empty = el("div", "empty-state");
      empty.appendChild(el("p", "muted", "Nenhum roteiro encontrado com estes filtros."));
      container.appendChild(empty);
      return;
    }

    state.scripts.forEach((script) => {
      const btn = el("button", `script-row${script.id === state.selectedScriptId ? " is-selected" : ""}`);
      btn.type = "button";
      btn.addEventListener("click", () => selectScript(script.id));

      const top = el("div", "script-row-top");
      top.appendChild(el("span", "script-row-num", `#${String(script.sequence_num).padStart(2, "0")} · ${script.batch_date}`));
      top.appendChild(el("span", `badge badge-${script.status}`, STATUS_LABELS[script.status] || script.status));

      const title = el("div", "script-row-title", script.title);

      const meta = el("div", "script-row-meta");
      meta.appendChild(el("span", `badge badge-${script.intent}`, INTENT_LABELS[script.intent] || script.intent));
      meta.appendChild(el("span", "mono", `${script.word_count} pal · ~${script.est_seconds}s`));
      if (script.qa_warnings && script.qa_warnings.length > 0) {
        meta.appendChild(el("span", "badge badge-qa-warn", `QA: ${script.qa_warnings.length}`));
      }

      btn.append(top, title, meta);
      container.appendChild(btn);
    });
  }

  function selectScript(scriptId) {
    state.selectedScriptId = scriptId;
    const rec = state.scripts.find((s) => s.id === scriptId) || null;
    renderScriptList();
    renderEditor(rec);
  }

  function updateLiveSpeechMeter() {
    const text = $("ed-content").value.trim();
    const words = text ? text.split(/\s+/).length : 0;
    const est = words ? Math.max(1, Math.round(words / 2.4)) : 0;
    $("ed-speech-meter").textContent = `${words} palavras · ~${est}s`;
  }

  function renderEditor(rec) {
    if (!rec) {
      $("editor-empty").classList.remove("is-hidden");
      $("editor-body").classList.add("is-hidden");
      return;
    }
    $("editor-empty").classList.add("is-hidden");
    $("editor-body").classList.remove("is-hidden");

    const badgeIntent = $("ed-badge-intent");
    badgeIntent.className = `badge badge-${rec.intent}`;
    badgeIntent.textContent = INTENT_LABELS[rec.intent] || rec.intent;

    const badgeStatus = $("ed-badge-status");
    badgeStatus.className = `badge badge-${rec.status}`;
    badgeStatus.textContent = STATUS_LABELS[rec.status] || rec.status;

    $("ed-meta-id").textContent = rec.id;
    $("ed-meta-rev").textContent = `rev.${rec.revision_count}`;
    $("ed-title").value = rec.title;
    $("ed-intent").value = rec.intent;
    $("ed-target-sec").value = rec.target_seconds;
    $("ed-content").value = rec.content;
    $("ed-notes").value = rec.notes || "";
    $("ed-regen-instruction").value = "";
    updateLiveSpeechMeter();

    const qaBox = $("ed-qa-box");
    if (rec.qa_warnings && rec.qa_warnings.length > 0) {
      qaBox.textContent = `Alertas de QA: ${rec.qa_warnings.join(" | ")}`;
      qaBox.classList.remove("is-hidden");
    } else {
      qaBox.classList.add("is-hidden");
    }
  }

  function renderExamples() {
    const list = $("examples-list");
    list.textContent = "";
    if (state.examples.length === 0) {
      list.appendChild(el("p", "muted", "Nenhum exemplo real cadastrado ainda."));
      return;
    }
    state.examples.forEach((ex) => {
      const card = el("div", "item-card");
      const head = el("div", "row-between");
      const left = el("div", "editor-meta-row");
      left.appendChild(el("span", `badge badge-${ex.intent}`, INTENT_LABELS[ex.intent] || ex.intent));
      left.appendChild(el("strong", "", ex.title));

      const delBtn = el("button", "btn btn-danger-ghost btn-sm", "Remover");
      delBtn.type = "button";
      delBtn.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/v1/style-examples/${ex.id}`, { method: "DELETE" });
          showToast("Exemplo removido.", "success");
          await loadExamples();
          await loadProfile();
        } catch (err) {
          showToast(err.message, "error");
        }
      });

      head.append(left, delBtn);
      card.append(head, el("p", "item-card-text", ex.content));
      list.appendChild(card);
    });
  }

  function renderJobs() {
    const list = $("jobs-list");
    list.textContent = "";
    if (state.jobs.length === 0) {
      list.appendChild(el("p", "muted", "Nenhum job assíncrono executado ainda."));
      return;
    }
    state.jobs.forEach((job) => {
      const card = el("div", "item-card");
      const head = el("div", "row-between");
      const badgeCls =
        job.status === "completed" ? "badge-approved"
          : job.status === "failed" ? "badge-rejected"
            : job.status === "running" ? "badge-recorded" : "badge-draft";

      head.append(el("strong", "mono", `${job.job_type} (${job.id})`), el("span", `badge ${badgeCls}`, job.status));
      const detail = job.error_message
        ? `Erro: ${job.error_message}`
        : `Criado: ${job.created_at} · Atualizado: ${job.updated_at}`;
      card.append(head, el("p", "small muted mono", detail));
      list.appendChild(card);
    });
  }

  // --- Background Job Polling ---
  function trackJob(jobId, label, onCompleted) {
    if (state.pollTimer) window.clearInterval(state.pollTimer);
    state.pollingJobId = jobId;
    $("active-job-text").textContent = `${label} (${jobId})...`;
    $("active-job-banner").classList.remove("is-hidden");

    state.pollTimer = window.setInterval(async () => {
      try {
        const res = await apiFetch(`/api/v1/jobs/${jobId}`);
        const job = res.data;
        if (job.status === "completed") {
          window.clearInterval(state.pollTimer);
          state.pollTimer = null;
          $("active-job-banner").classList.add("is-hidden");
          showToast(`${label} concluído com sucesso!`, "success");
          await onCompleted(job);
          await refreshJobs();
        } else if (job.status === "failed") {
          window.clearInterval(state.pollTimer);
          state.pollTimer = null;
          $("active-job-banner").classList.add("is-hidden");
          showToast(`Falha no job: ${job.error_message || "erro desconhecido"}`, "error");
          await refreshJobs();
        }
      } catch (err) {
        window.clearInterval(state.pollTimer);
        state.pollTimer = null;
        $("active-job-banner").classList.add("is-hidden");
      }
    }, 2500);
  }

  // --- Actions ---
  async function saveCurrentScript() {
    if (!state.selectedScriptId) return;
    const btn = $("btn-save-script");
    btn.disabled = true;
    try {
      const payload = {
        title: $("ed-title").value.trim(),
        intent: $("ed-intent").value,
        target_seconds: Number($("ed-target-sec").value) || 45,
        content: $("ed-content").value.trim(),
        notes: $("ed-notes").value.trim(),
      };
      const res = await apiFetch(`/api/v1/scripts/${state.selectedScriptId}`, { method: "PATCH", body: payload });
      const idx = state.scripts.findIndex((s) => s.id === res.data.id);
      if (idx !== -1) state.scripts[idx] = res.data;
      renderScriptList();
      renderEditor(res.data);
      showToast("Roteiro salvo e QA atualizado!", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  }

  async function setCurrentStatus(newStatus) {
    if (!state.selectedScriptId) return;
    try {
      const res = await apiFetch(`/api/v1/scripts/${state.selectedScriptId}/status`, {
        method: "POST",
        body: { status: newStatus, notes: $("ed-notes").value.trim() },
      });
      const idx = state.scripts.findIndex((s) => s.id === res.data.id);
      if (idx !== -1) state.scripts[idx] = res.data;
      renderKpis();
      renderScriptList();
      renderEditor(res.data);
      await loadBatches();
      showToast(`Status alterado para ${STATUS_LABELS[newStatus]}.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function regenerateCurrentScript() {
    if (!state.selectedScriptId) return;
    const btn = $("btn-regen-script");
    btn.disabled = true;
    btn.textContent = "Regenerando...";
    try {
      const res = await apiFetch(`/api/v1/scripts/${state.selectedScriptId}/regenerate`, {
        method: "POST",
        body: {
          instruction: $("ed-regen-instruction").value.trim(),
          target_seconds: Number($("ed-target-sec").value) || 45,
        },
      });
      const idx = state.scripts.findIndex((s) => s.id === res.data.id);
      if (idx !== -1) state.scripts[idx] = res.data;
      renderScriptList();
      renderEditor(res.data);
      showToast("Nova versão gerada na nuvem via Gemini!", "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Regenerar com IA";
    }
  }

  async function downloadFile(url, filename) {
    try {
      const text = await apiFetch(url);
      const blob = new Blob([typeof text === "string" ? text : JSON.stringify(text, null, 2)], { type: "text/plain;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(a.href);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // --- Event Binding ---
  function bindEvents() {
    // Theme toggle (sun/moon button in top-left)
    $("btn-theme-toggle").addEventListener("click", toggleTheme);

    // Tabs
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    // Auth
    $("btn-open-auth").addEventListener("click", () => openAuthGate());
    $("auth-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      state.apiKey = $("input-api-key").value.trim();
      localStorage.setItem(STORAGE_KEY, state.apiKey);
      await loadAllData();
    });

    // Filters
    $("filter-date").addEventListener("change", (e) => {
      state.filters.date = e.target.value;
      loadScripts();
    });
    $("filter-intent").addEventListener("change", (e) => {
      state.filters.intent = e.target.value;
      loadScripts();
    });
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".seg-btn").forEach((b) => b.classList.remove("is-active"));
        btn.classList.add("is-active");
        state.filters.status = btn.dataset.status;
        loadScripts();
      });
    });

    let searchTimer = null;
    $("filter-search").addEventListener("input", (e) => {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(() => {
        state.filters.q = e.target.value.trim();
        loadScripts();
      }, 240);
    });

    // Batch Export
    $("btn-export-batch-md").addEventListener("click", () => {
      const dateStr = state.filters.date || (state.batches[0] && state.batches[0].date);
      if (!dateStr) {
        showToast("Selecione um lote para exportar.", "error");
        return;
      }
      const st = state.filters.status ? `&status=${state.filters.status}` : "";
      downloadFile(`/api/v1/batches/${dateStr}/export?format=md${st}`, `pacote_${dateStr}.md`);
    });

    // Editor actions
    $("ed-content").addEventListener("input", updateLiveSpeechMeter);
    $("btn-save-script").addEventListener("click", saveCurrentScript);
    $("btn-regen-script").addEventListener("click", regenerateCurrentScript);
    document.querySelectorAll("[data-set-status]").forEach((btn) => {
      btn.addEventListener("click", () => setCurrentStatus(btn.dataset.setStatus));
    });

    $("btn-copy-tts").addEventListener("click", async () => {
      const text = $("ed-content").value.trim();
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        showToast("Texto fonético copiado para a área de transferência!", "success");
      } catch {
        showToast("Não foi possível copiar automaticamente.", "error");
      }
    });

    $("btn-export-txt").addEventListener("click", () => {
      if (!state.selectedScriptId) return;
      downloadFile(`/api/v1/scripts/${state.selectedScriptId}/export?format=txt`, `${state.selectedScriptId}.txt`);
    });

    $("btn-delete-script").addEventListener("click", async () => {
      if (!state.selectedScriptId || !window.confirm("Excluir este roteiro permanentemente?")) return;
      try {
        await apiFetch(`/api/v1/scripts/${state.selectedScriptId}`, { method: "DELETE" });
        showToast("Roteiro excluído.", "success");
        state.selectedScriptId = null;
        await loadBatches();
        await loadScripts();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Batch Modal
    const closeModal = () => $("batch-modal").classList.add("is-hidden");
    $("btn-open-batch-modal").addEventListener("click", () => {
      $("batch-date").value = new Date().toISOString().slice(0, 10);
      $("batch-modal").classList.remove("is-hidden");
      $("batch-campaign").focus();
    });
    $("btn-close-batch-modal").addEventListener("click", closeModal);
    $("btn-cancel-batch").addEventListener("click", closeModal);
    $("batch-modal").addEventListener("click", (e) => {
      if (e.target === $("batch-modal")) closeModal();
    });

    $("batch-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const count = Number($("batch-count").value) || 10;
      const dateStr = $("batch-date").value;
      const campaign = $("batch-campaign").value.trim();
      try {
        const res = await apiFetch("/api/v1/batches", {
          method: "POST",
          body: { count, date: dateStr, campaign, sync: false },
        });
        closeModal();
        showToast(`Lote de ${count} roteiros enfileirado na nuvem!`, "success");
        trackJob(res.data.id, `Gerando ${count} roteiros (${dateStr})`, async () => {
          state.filters.date = dateStr;
          await loadBatches();
          await loadScripts();
        });
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Style & Instagram
    $("instagram-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const urls = $("ig-urls").value.split(/\r?\n/).map((u) => u.trim()).filter(Boolean);
      if (urls.length === 0) {
        showToast("Cole pelo menos 1 URL do Instagram.", "error");
        return;
      }
      try {
        const res = await apiFetch("/api/v1/style-profile/ingest-instagram", {
          method: "POST",
          body: { urls, rebuild_manual: $("ig-rebuild").checked, sync: false },
        });
        $("ig-urls").value = "";
        showToast("Ingestão do Instagram iniciada na nuvem!", "success");
        trackJob(res.data.id, `Transcrevendo ${urls.length} vídeo(s) do Instagram`, async () => {
          await loadExamples();
          await loadProfile();
        });
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("btn-toggle-add-example").addEventListener("click", () => $("add-example-form").classList.toggle("is-hidden"));
    $("btn-cancel-example").addEventListener("click", () => $("add-example-form").classList.add("is-hidden"));
    $("add-example-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/v1/style-examples", {
          method: "POST",
          body: {
            intent: $("ex-intent").value,
            title: $("ex-title").value.trim(),
            content: $("ex-content").value.trim(),
          },
        });
        $("ex-title").value = "";
        $("ex-content").value = "";
        $("add-example-form").classList.add("is-hidden");
        showToast("Exemplo real salvo!", "success");
        await loadExamples();
        await loadProfile();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("profile-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/api/v1/style-profile", {
          method: "PUT",
          body: {
            client_name: $("prof-client").value.trim(),
            default_cta: $("prof-cta").value.trim(),
            niche_context: $("prof-niche").value.trim(),
            manual_markdown: $("prof-manual").value.trim(),
          },
        });
        await loadProfile();
        showToast("Manual de Tom de Voz salvo!", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("btn-rebuild-manual").addEventListener("click", async () => {
      try {
        const res = await apiFetch("/api/v1/style-profile/rebuild-manual", { method: "POST", body: { sync: false } });
        showToast("Reconstrução do Manual iniciada na nuvem!", "success");
        trackJob(res.data.id, "Reconstruindo Manual de Tom de Voz", async () => {
          await loadProfile();
        });
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("btn-refresh-jobs").addEventListener("click", refreshJobs);

    // Keyboard shortcuts
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && state.activeView === "roteiros" && state.selectedScriptId) {
        e.preventDefault();
        saveCurrentScript();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const currentTheme = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(currentTheme);
    bindEvents();
    loadAllData();
  });
})();
