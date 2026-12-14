/* PolicyMind / Chitti — Vanilla JavaScript
   Backend routes used: POST /auth/login, GET /auth/me, POST /ask.
   Document management routes are configurable below and must be implemented
   with Admin authorization on the server before they can perform real changes. */
(() => {
  "use strict";

  const API = {
    login: "/auth/login",
    me: "/auth/me",
    ask: "/ask",
    documents: "/documents",
    upload: "/documents/upload"
  };

  const $ = (id) => document.getElementById(id);
  const state = {
    token: null,
    user: null,
    chats: [],
    activeChatId: null,
    busy: false,
    pendingDelete: null,
    toastTimer: null
  };

  const loginView = $("loginView");
  const appView = $("appView");
  const loginForm = $("loginForm");
  const loginButton = $("loginButton");
  const loginError = $("loginError");
  const passwordInput = $("password");
  const questionInput = $("questionInput");
  const messages = $("messages");
  const welcomeView = $("welcomeView");
  const chatHistory = $("chatHistory");
  const documentsModal = $("documentsModal");
  const confirmModal = $("confirmModal");

  function showToast(message) {
    const toast = $("toast");
    toast.textContent = message;
    toast.classList.add("visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.remove("visible"), 3200);
  }

  async function apiRequest(url, options = {}) {
    const headers = new Headers(options.headers || {});
    if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    headers.set("Accept", "application/json");
    let response;
    try {
      response = await fetch(url, { ...options, headers });
    } catch {
      throw new Error("Cannot reach the local server. Check that PolicyMind is running.");
    }
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json")
      ? await response.json().catch(() => ({}))
      : await response.text().catch(() => "");
    if (!response.ok) {
      const detail = payload && typeof payload === "object" ? payload.detail : "";
      if (response.status === 401) {
        clearSession();
        showLogin();
      }
      throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status}).`);
    }
    return payload;
  }

  function clearSession() {
    state.token = null;
    state.user = null;
    // Keep tokens in memory only; do not store JWTs in localStorage.
  }

  function showLogin() {
    appView.hidden = true;
    loginView.hidden = false;
    $("username").focus();
  }

  function showApp() {
    loginView.hidden = true;
    appView.hidden = false;
    const name = state.user?.full_name || state.user?.name || state.user?.email || "User";
    const role = String(state.user?.role_name || state.user?.role || "").toLowerCase();
    $("userName").textContent = name;
    $("userRole").textContent = role ? role.charAt(0).toUpperCase() + role.slice(1) : "User";
    $("userAvatar").textContent = name.trim().charAt(0).toUpperCase() || "U";
    // Admin controls are shown only from the role returned by the backend.
    $("manageDocumentsButton").hidden = role !== "admin";
    startNewChat();
    renderHistory();
  }

  function normalizeRole(me) {
    return String(me?.role_name || me?.role || me?.user?.role_name || "").toLowerCase();
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    loginError.hidden = true;
    loginButton.disabled = true;
    loginButton.textContent = "Signing in…";
    const username = $("username").value.trim();
    const password = passwordInput.value;
    try {
      // OAuth2PasswordRequestForm expects form-encoded username/password.
      const body = new URLSearchParams({ username, password });
      const result = await apiRequest(API.login, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body
      });
      if (!result.access_token) throw new Error("Login response did not include an access token.");
      state.token = result.access_token;
      const me = await apiRequest(API.me);
      state.user = me;
      if (!normalizeRole(me) && result.role) state.user.role_name = result.role;
      showApp();
      showToast("Welcome to Chitti!");
    } catch (error) {
      clearSession();
      loginError.textContent = error.message || "Sign in failed. Check your credentials.";
      loginError.hidden = false;
    } finally {
      loginButton.disabled = false;
      loginButton.textContent = "Sign in";
    }
  });

  $("togglePassword").addEventListener("click", () => {
    const isPassword = passwordInput.type === "password";
    passwordInput.type = isPassword ? "text" : "password";
    $("togglePassword").textContent = isPassword ? "Hide" : "Show";
    $("togglePassword").setAttribute("aria-label", isPassword ? "Hide password" : "Show password");
  });

  $("logoutButton").addEventListener("click", () => {
    clearSession();
    state.chats = [];
    state.activeChatId = null;
    messages.replaceChildren();
    loginForm.reset();
    showLogin();
    showToast("You have signed out.");
  });

  function createChat() {
    return {
      id: (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`),
      title: "New chat",
      messages: [],
      createdAt: Date.now()
    };
  }

  function startNewChat() {
    const chat = createChat();
    state.chats.unshift(chat);
    state.activeChatId = chat.id;
    renderHistory();
    renderActiveChat();
    questionInput.value = "";
    questionInput.focus();
  }

  function getActiveChat() {
    return state.chats.find((chat) => chat.id === state.activeChatId);
  }

  function renderHistory() {
    chatHistory.replaceChildren();
    state.chats.forEach((chat) => {
      const row = document.createElement("div");
      row.className = `history-item${chat.id === state.activeChatId ? " active" : ""}`;
      const open = document.createElement("button");
      open.type = "button";
      open.className = "history-open";
      open.textContent = `▱  ${chat.title}`;
      open.title = chat.title;
      open.addEventListener("click", () => {
        state.activeChatId = chat.id;
        renderHistory();
        renderActiveChat();
        closeSidebarOnMobile();
      });
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "history-delete";
      remove.textContent = "×";
      remove.title = "Delete chat";
      remove.setAttribute("aria-label", `Delete chat ${chat.title}`);
      remove.addEventListener("click", () => {
        state.chats = state.chats.filter((item) => item.id !== chat.id);
        if (state.activeChatId === chat.id) {
          state.activeChatId = state.chats[0]?.id || null;
          if (!state.activeChatId) startNewChat();
          else renderActiveChat();
        }
        renderHistory();
      });
      row.append(open, remove);
      chatHistory.append(row);
    });
  }

  function renderActiveChat() {
    const chat = getActiveChat();
    messages.replaceChildren();
    welcomeView.hidden = Boolean(chat && chat.messages.length);
    if (!chat) return;
    chat.messages.forEach((message) => appendMessageToDOM(message));
    scrollChatToBottom();
  }
  
  function escapeHTML(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[char]);
  }

  function formatInline(text) {
    return text
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*(.+?)\*/g, "<em>$1</em>");
  }

  function renderMarkdown(content) {
    const lines = escapeHTML(content || "").split(/\r?\n/);
    const output = [];
    let listType = null;

    function closeList() {
      if (listType) {
        output.push(listType === "ol" ? "</ol>" : "</ul>");
        listType = null;
      }
    }

    for (const line of lines) {
      const trimmed = line.trim();

      if (!trimmed) {
        closeList();
        continue;
      }

      const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
      const bullet = trimmed.match(/^[-*]\s+(.+)$/);
      const numbered = trimmed.match(/^\d+[.)]\s+(.+)$/);

      if (heading) {
        closeList();
        const level = heading[1].length;
        output.push(
          `<h${level}>${formatInline(heading[2])}</h${level}>`
        );
      } else if (bullet || numbered) {
        const nextType = numbered ? "ol" : "ul";

        if (listType !== nextType) {
          closeList();
          output.push(nextType === "ol" ? "<ol>" : "<ul>");
          listType = nextType;
        }

        output.push(
          `<li>${formatInline((bullet || numbered)[1])}</li>`
        );
      } else {
        closeList();
        output.push(`<p>${formatInline(trimmed)}</p>`);
      }
    }

    closeList();
    return output.join("");
  }



  function appendMessageToDOM(message) {
    const wrapper = document.createElement("article");
    wrapper.className = `message ${message.role === "user" ? "user-message" : "assistant-message"}`;

    if (message.role !== "user") {
      const avatar = document.createElement("div");
      avatar.className = "message-avatar";
      avatar.textContent = "✦";
      wrapper.append(avatar);
    }

    const body = document.createElement("div");
    body.className = "message-body";

    if (message.role !== "user") {
      const label = document.createElement("span");
      label.className = "message-label";
      label.textContent = "Chitti";
      body.append(label);
    }

    const text = document.createElement("div");
    text.className = "answer-text";

    if (message.role === "user") {
      text.textContent = message.content;
    } else {
      text.innerHTML = renderMarkdown(message.content);
    }

    body.append(text);
    wrapper.append(body);
    messages.append(wrapper);
  }

  function addMessage(role, content, sources = []) {
    const chat = getActiveChat();
    if (!chat) return;
    const item = { role, content, sources };
    chat.messages.push(item);
    if (role === "user" && chat.title === "New chat") {
      chat.title = content.trim().replace(/\s+/g, " ").slice(0, 34) || "New chat";
      renderHistory();
    }
    welcomeView.hidden = true;
    appendMessageToDOM(item);
    scrollChatToBottom();
  }

  function scrollChatToBottom() {
    const panel = $("chatPanel");
    requestAnimationFrame(() => { panel.scrollTop = panel.scrollHeight; });
  }

  async function askQuestion(question) {
    const cleanQuestion = question.trim();
    if (!cleanQuestion || state.busy) return;
    if (!state.token) {
      showLogin();
      return;
    }
    if (!getActiveChat()) startNewChat();
    addMessage("user", cleanQuestion);
    questionInput.value = "";
    resizeTextarea();
    state.busy = true;
    $("sendButton").disabled = true;
    const typing = document.createElement("article");
    typing.className = "message assistant-message";
    typing.id = "typingIndicator";
    const avatar = document.createElement("div");
    avatar.className = "message-avatar";
    avatar.textContent = "✦";
    const text = document.createElement("div");
    text.className = "typing-indicator";
    text.textContent = "Chitti is thinking…";
    typing.append(avatar, text);
    messages.append(typing);
    scrollChatToBottom();
    try {
      const result = await apiRequest(API.ask, {
        method: "POST",
        body: JSON.stringify({ question: cleanQuestion })
      });
      typing.remove();

      const answer = (result.answer || "").trim();

      addMessage(
        "assistant",
        answer || "I couldn't find sufficient information in the available policy documents to answer this question. Can I help you with something else?"
      );
    } catch (error) {
      typing.remove();
      addMessage("assistant", `I couldn't complete that request. ${error.message}`);
    } finally {
      state.busy = false;
      $("sendButton").disabled = false;
      questionInput.focus();
    }
  }

  $("questionForm").addEventListener("submit", (event) => {
    event.preventDefault();
    askQuestion(questionInput.value);
  });
  $("newChatButton").addEventListener("click", () => {
    startNewChat();
    closeSidebarOnMobile();
  });
  document.querySelectorAll("[data-question]").forEach((button) => {
    button.addEventListener("click", () => askQuestion(button.dataset.question || ""));
  });
  questionInput.addEventListener("input", resizeTextarea);
  questionInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("questionForm").requestSubmit();
    }
  });
  function resizeTextarea() {
    questionInput.style.height = "auto";
    questionInput.style.height = `${Math.min(questionInput.scrollHeight, 180)}px`;
  }

  function closeSidebarOnMobile() {
    $("sidebar").classList.remove("open");
    $("sidebarBackdrop").classList.remove("visible");
  }
  $("openSidebar").addEventListener("click", () => {
    $("sidebar").classList.add("open");
    $("sidebarBackdrop").classList.add("visible");
  });
  $("closeSidebar").addEventListener("click", closeSidebarOnMobile);
  $("sidebarBackdrop").addEventListener("click", closeSidebarOnMobile);

  // Document manager routes are placeholders until matching FastAPI endpoints exist.
  $("manageDocumentsButton").addEventListener("click", async () => {
    if (normalizeRole(state.user) !== "admin") {
      showToast("Admin access is required.");
      return;
    }
    documentsModal.hidden = false;
    await loadDocuments();
  });
  $("closeDocuments").addEventListener("click", () => { documentsModal.hidden = true; });
  $("refreshDocuments").addEventListener("click", loadDocuments);

  async function loadDocuments() {
    const list = $("documentList");
    list.replaceChildren();
    const loading = document.createElement("p");
    loading.className = "muted";
    loading.textContent = "Loading documents…";
    list.append(loading);
    try {
      const result = await apiRequest(API.documents);
      const docs = Array.isArray(result) ? result : (result.documents || []);
      list.replaceChildren();
      if (!docs.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.textContent = "No documents found.";
        list.append(empty);
        return;
      }
      docs.forEach((doc) => {
        const filename = doc.filename || doc.title || "Untitled PDF";
        const row = document.createElement("div");
        row.className = "document-row";
        const icon = document.createElement("span");
        icon.className = "document-icon";
        icon.textContent = "▤";
        const name = document.createElement("span");
        name.className = "document-name";
        name.textContent = filename;
        const del = document.createElement("button");
        del.type = "button";
        del.className = "danger-button";
        del.textContent = "Delete";
        del.addEventListener("click", () => openDeleteConfirmation(doc, filename));
        row.append(icon, name, del);
        list.append(row);
      });
    } catch (error) {
      list.replaceChildren();
      const message = document.createElement("p");
      message.className = "muted";
      message.textContent = error.message.includes("404")
        ? "Document management endpoints are not implemented yet. The upload/delete UI is ready, but backend routes must be added."
        : error.message;
      list.append(message);
    }
  }

  $("uploadForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (normalizeRole(state.user) !== "admin") return showToast("Admin access is required.");
    const file = $("pdfFile").files[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf") || (file.type && file.type !== "application/pdf")) {
      setDocumentMessage("Choose a PDF file only.", true);
      return;
    }
    const formData = new FormData();
    formData.append("file", file);
    $("uploadButton").disabled = true;
    $("uploadButton").textContent = "Uploading…";
    try {
      await apiRequest(API.upload, { method: "POST", body: formData });
      setDocumentMessage("PDF uploaded successfully.");
      $("uploadForm").reset();
      await loadDocuments();
      showToast("Document uploaded.");
    } catch (error) {
      setDocumentMessage(error.message, true);
    } finally {
      $("uploadButton").disabled = false;
      $("uploadButton").textContent = "Upload PDF";
    }
  });

  function setDocumentMessage(message, isError = false) {
    const element = $("documentMessage");
    element.textContent = message;
    element.classList.toggle("error", isError);
  }

  function openDeleteConfirmation(doc, filename) {
    state.pendingDelete = doc;
    $("confirmDescription").textContent = `“${filename}” will be removed. This action cannot be undone.`;
    confirmModal.hidden = false;
  }
  $("cancelDelete").addEventListener("click", () => {
    state.pendingDelete = null;
    confirmModal.hidden = true;
  });
  $("confirmDelete").addEventListener("click", async () => {
    if (!state.pendingDelete) return;
    if (normalizeRole(state.user) !== "admin") {
      confirmModal.hidden = true;
      return showToast("Admin access is required.");
    }
    const doc = state.pendingDelete;
    const id = doc.document_id ?? doc.id;
    if (id === undefined || id === null) {
      confirmModal.hidden = true;
      showToast("The document API must return document_id before deletion can work.");
      return;
    }
    const button = $("confirmDelete");
    button.disabled = true;
    button.textContent = "Deleting…";
    try {
      await apiRequest(`${API.documents}/${encodeURIComponent(id)}`, { method: "DELETE" });
      confirmModal.hidden = true;
      documentsModal.hidden = false;
      state.pendingDelete = null;
      setDocumentMessage("Document deleted.");
      await loadDocuments();
      showToast("Document deleted.");
    } catch (error) {
      showToast(`Delete failed: ${error.message}`);
    } finally {
      button.disabled = false;
      button.textContent = "Yes, delete";
    }
  });

  // Close dialogs on backdrop click; never silently delete anything.
  documentsModal.addEventListener("click", (event) => {
    if (event.target === documentsModal) documentsModal.hidden = true;
  });
  confirmModal.addEventListener("click", (event) => {
    if (event.target === confirmModal) {
      confirmModal.hidden = true;
      state.pendingDelete = null;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      documentsModal.hidden = true;
      confirmModal.hidden = true;
      state.pendingDelete = null;
      closeSidebarOnMobile();
    }
  });
})();
