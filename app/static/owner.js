(() => {
  let csrfToken = "";
  let editingProductId = null;
  let allProducts = [];
  let allOrders = [];
  let activeOrderFilter = "all";

  const sidebar = document.getElementById("sidebar");
  const sidebarBackdrop = document.getElementById("sidebar-backdrop");
  const menuBtn = document.getElementById("menu-btn");

  const sidebarStoreName = document.getElementById("sidebar-store-name");
  const topbarStoreName = document.getElementById("topbar-store-name");
  const storeAvatar = document.getElementById("store-avatar");
  const storeLinkText = document.getElementById("store-link-text");
  const openLinkBtn = document.getElementById("open-link-btn");
  const apiKeyText = document.getElementById("api-key-text");
  const noticeEl = document.getElementById("notice");

  const navDashboard = document.getElementById("nav-dashboard");
  const navProducts = document.getElementById("nav-products");
  const navOrders = document.getElementById("nav-orders");

  const viewDashboard = document.getElementById("view-dashboard");
  const viewProducts = document.getElementById("view-products");
  const viewOrders = document.getElementById("view-orders");

  const statProducts = document.getElementById("stat-products");
  const statTotalOrders = document.getElementById("stat-total-orders");
  const statDoneOrders = document.getElementById("stat-done-orders");
  const statNewOrders = document.getElementById("stat-new-orders");
  const recentOrdersList = document.getElementById("recent-orders-list");

  const productForm = document.getElementById("product-form");
  const productFormTitle = document.getElementById("product-form-title");
  const toggleAddBtn = document.getElementById("toggle-add-btn");
  const cancelProductBtn = document.getElementById("cancel-product-btn");
  const saveProductBtn = document.getElementById("save-product-btn");
  const prodNameInput = document.getElementById("prod-name");
  const prodUnitInput = document.getElementById("prod-unit");
  const prodPriceInput = document.getElementById("prod-price");
  const prodStockInput = document.getElementById("prod-stock");
  const productSearch = document.getElementById("product-search");
  const productsContainer = document.getElementById("products-container");

  const filterAll = document.getElementById("filter-all");
  const filterNew = document.getElementById("filter-new");
  const filterDone = document.getElementById("filter-done");
  const filterCancelled = document.getElementById("filter-cancelled");
  const ordersContainer = document.getElementById("orders-container");

  function showNotice(message, type) {
    noticeEl.textContent = message;
    noticeEl.className = "notice " + (type || "success");
  }

  function clearNotice() {
    noticeEl.textContent = "";
    noticeEl.className = "notice hidden";
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function closeMobileSidebar() {
    sidebar.classList.remove("open");
    sidebarBackdrop.classList.remove("open");
  }

  async function apiFetch(url, options) {
    const opts = Object.assign({ credentials: "same-origin" }, options || {});
    opts.headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET") {
      opts.headers["X-CSRF-Token"] = csrfToken;
    }
    const res = await fetch(url, opts);
    if (res.status === 401) {
      window.location.href = "/login";
      throw new Error("Please log in again.");
    }
    let data = {};
    try {
      data = await res.json();
    } catch (_err) {
      data = {};
    }
    if (!res.ok) {
      throw new Error(data.detail || "Request failed.");
    }
    return data;
  }

  function orderStatusBadgeClass(status) {
    if (status === "done") return "badge badge-done";
    if (status === "cancelled") return "badge badge-cancelled";
    return "badge badge-new";
  }

  function formatItemsSummary(items) {
    if (!items || items.length === 0) return "-";
    return items.map((it) => `${it.qty} ${it.unit} ${it.name}`).join(", ");
  }

  function switchView(view) {
    clearNotice();
    closeMobileSidebar();

    viewDashboard.classList.toggle("hidden", view !== "dashboard");
    viewProducts.classList.toggle("hidden", view !== "products");
    viewOrders.classList.toggle("hidden", view !== "orders");

    navDashboard.classList.toggle("active", view === "dashboard");
    navProducts.classList.toggle("active", view === "products");
    navOrders.classList.toggle("active", view === "orders");

    if (view === "dashboard") {
      refreshAll();
    } else if (view === "products") {
      loadProducts();
    } else if (view === "orders") {
      loadOrders();
    }
  }

  function renderDashboard() {
    const doneCount = allOrders.filter((o) => o.status === "done").length;
    const newCount = allOrders.filter((o) => o.status === "new").length;
    const cancelledCount = allOrders.filter((o) => o.status === "cancelled").length;

    statProducts.textContent = String(allProducts.length);
    statTotalOrders.textContent = String(allOrders.length);
    statDoneOrders.textContent = String(doneCount);
    statNewOrders.textContent = String(newCount);

    filterAll.textContent = `All (${allOrders.length})`;
    filterNew.textContent = `New (${newCount})`;
    filterDone.textContent = `Done (${doneCount})`;
    filterCancelled.textContent = `Cancelled (${cancelledCount})`;

    recentOrdersList.replaceChildren();
    const recent = allOrders.slice(0, 5);
    if (recent.length === 0) {
      recentOrdersList.appendChild(el("div", "empty-state", "No orders yet."));
      return;
    }
    recent.forEach((order) => {
      const row = el("div", "recent-row");
      row.appendChild(el("span", "recent-id", `#${order.order_id}`));
      row.appendChild(el("span", "recent-items", formatItemsSummary(order.items)));
      row.appendChild(el("span", "recent-amt", `₹${order.total_rs}`));
      row.appendChild(el("span", orderStatusBadgeClass(order.status), order.status));
      recentOrdersList.appendChild(row);
    });
  }

  function renderProducts() {
    productsContainer.replaceChildren();
    const q = productSearch.value.trim().toLowerCase();
    const filtered = q
      ? allProducts.filter(
          (p) => p.name.toLowerCase().includes(q) || p.unit.toLowerCase().includes(q)
        )
      : allProducts;

    if (filtered.length === 0) {
      const msg = allProducts.length === 0
        ? "No products yet. Click '+ Add Product' to add your first item."
        : "No products match your search.";
      productsContainer.appendChild(el("div", "empty-state", msg));
      return;
    }

    const wrap = el("div", "table-wrap");
    const table = el("table");
    const thead = el("thead");
    const headRow = el("tr");
    ["#", "Product", "Unit", "Price (₹)", "Stock", "Status", "Action"].forEach((label) => {
      headRow.appendChild(el("th", "", label));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    filtered.forEach((product, idx) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", String(idx + 1)));
      tr.appendChild(el("td", "", product.name));
      tr.appendChild(el("td", "", product.unit));
      tr.appendChild(el("td", "", `₹${product.price_rs}`));
      tr.appendChild(el("td", "", product.stock));

      const statusTd = el("td");
      const stockNum = Number(product.stock);
      if (!Number.isNaN(stockNum) && stockNum <= 0) {
        statusTd.appendChild(el("span", "badge badge-out", "Out of Stock"));
      } else if (!Number.isNaN(stockNum) && stockNum <= 5) {
        statusTd.appendChild(el("span", "badge badge-low", "Low Stock"));
      } else {
        statusTd.appendChild(el("span", "badge badge-instock", "In Stock"));
      }
      tr.appendChild(statusTd);

      const actionTd = el("td");
      const editBtn = el("button", "btn-outline btn-sm", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", () => {
        editingProductId = product.id;
        productFormTitle.textContent = "Edit Product";
        prodNameInput.value = product.name;
        prodUnitInput.value = product.unit;
        prodPriceInput.value = product.price_rs;
        prodStockInput.value = product.stock;
        saveProductBtn.textContent = "Update Product";
        productForm.classList.remove("hidden");
        prodNameInput.focus();
      });
      actionTd.appendChild(editBtn);
      tr.appendChild(actionTd);

      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    productsContainer.appendChild(wrap);
  }

  function renderOrders() {
    ordersContainer.replaceChildren();
    const filtered = activeOrderFilter === "all"
      ? allOrders
      : allOrders.filter((o) => o.status === activeOrderFilter);

    if (filtered.length === 0) {
      const label = activeOrderFilter === "all"
        ? "No orders yet."
        : `No ${activeOrderFilter} orders.`;
      ordersContainer.appendChild(el("div", "empty-state", label));
      return;
    }

    const wrap = el("div", "table-wrap");
    const table = el("table");
    const thead = el("thead");
    const headRow = el("tr");
    ["#", "Customer", "Items", "Amount", "Status", "Action"].forEach((label) => {
      headRow.appendChild(el("th", "", label));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    filtered.forEach((order) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", `#${order.order_id}`));
      tr.appendChild(el("td", "", order.phone));
      tr.appendChild(el("td", "", formatItemsSummary(order.items)));
      tr.appendChild(el("td", "", `₹${order.total_rs}`));

      const statusTd = el("td");
      statusTd.appendChild(el("span", orderStatusBadgeClass(order.status), order.status));
      tr.appendChild(statusTd);

      const actionTd = el("td");
      if (order.status === "new") {
        const doneBtn = el("button", "btn btn-blue btn-sm", "Mark Done");
        doneBtn.type = "button";
        doneBtn.addEventListener("click", async () => {
          doneBtn.disabled = true;
          clearNotice();
          try {
            await apiFetch(`/api/orders/${encodeURIComponent(order.order_id)}/done`, {
              method: "POST",
            });
            showNotice(`Order #${order.order_id} marked done.`, "success");
            await loadOrders();
          } catch (err) {
            showNotice(err.message, "error");
            doneBtn.disabled = false;
          }
        });
        actionTd.appendChild(doneBtn);
      } else {
        actionTd.textContent = "-";
      }
      tr.appendChild(actionTd);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    ordersContainer.appendChild(wrap);
  }

  function closeProductForm() {
    editingProductId = null;
    productForm.reset();
    productFormTitle.textContent = "Add Product";
    saveProductBtn.textContent = "Save Product";
    productForm.classList.add("hidden");
  }

  async function loadMe() {
    const me = await apiFetch("/api/owner/me");
    csrfToken = me.csrf_token;
    sidebarStoreName.textContent = me.name;
    topbarStoreName.textContent = me.name;
    storeAvatar.textContent = (me.name || "S").trim().charAt(0).toUpperCase();
    document.title = `${me.name} - Store Dashboard`;
    const fullUrl = `${window.location.origin}${me.store_link}`;
    storeLinkText.textContent = fullUrl;
    openLinkBtn.href = me.store_link;
    apiKeyText.textContent = me.api_key;
  }

  async function loadProducts() {
    try {
      const data = await apiFetch("/api/products");
      allProducts = data.products || [];
      renderDashboard();
      renderProducts();
    } catch (err) {
      showNotice(err.message, "error");
    }
  }

  async function loadOrders() {
    try {
      const data = await apiFetch("/api/orders");
      allOrders = data.orders || [];
      renderDashboard();
      renderOrders();
    } catch (err) {
      showNotice(err.message, "error");
    }
  }

  async function refreshAll() {
    await Promise.all([loadProducts(), loadOrders()]);
  }

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      showNotice(`${label} copied.`, "success");
    } catch (_err) {
      showNotice(`Copy failed. Please copy ${label} manually.`, "error");
    }
  }

  menuBtn.addEventListener("click", () => {
    sidebar.classList.add("open");
    sidebarBackdrop.classList.add("open");
  });
  sidebarBackdrop.addEventListener("click", closeMobileSidebar);

  navDashboard.addEventListener("click", () => switchView("dashboard"));
  navProducts.addEventListener("click", () => switchView("products"));
  navOrders.addEventListener("click", () => switchView("orders"));

  document.getElementById("view-all-orders-btn").addEventListener("click", () => switchView("orders"));
  document.getElementById("refresh-dash-btn").addEventListener("click", refreshAll);
  document.getElementById("refresh-orders-btn").addEventListener("click", loadOrders);

  document.getElementById("copy-link-btn").addEventListener("click", () => {
    copyText(storeLinkText.textContent, "Customer link");
  });
  document.getElementById("copy-key-btn").addEventListener("click", () => {
    copyText(apiKeyText.textContent, "API key");
  });

  productSearch.addEventListener("input", renderProducts);

  [filterAll, filterNew, filterDone, filterCancelled].forEach((btn) => {
    btn.addEventListener("click", () => {
      activeOrderFilter = btn.getAttribute("data-status") || "all";
      [filterAll, filterNew, filterDone, filterCancelled].forEach((b) => {
        b.classList.toggle("active", b === btn);
      });
      renderOrders();
    });
  });

  toggleAddBtn.addEventListener("click", () => {
    clearNotice();
    if (!productForm.classList.contains("hidden") && editingProductId === null) {
      closeProductForm();
      return;
    }
    editingProductId = null;
    productForm.reset();
    productFormTitle.textContent = "Add Product";
    saveProductBtn.textContent = "Save Product";
    productForm.classList.remove("hidden");
    prodNameInput.focus();
  });

  cancelProductBtn.addEventListener("click", closeProductForm);

  productForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearNotice();
    saveProductBtn.disabled = true;
    const payload = {
      name: prodNameInput.value,
      unit: prodUnitInput.value,
      price: prodPriceInput.value,
      stock: prodStockInput.value,
    };
    try {
      if (editingProductId !== null) {
        await apiFetch(`/api/products/${encodeURIComponent(editingProductId)}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        showNotice("Product updated.", "success");
      } else {
        await apiFetch("/api/products", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        showNotice("Product added.", "success");
      }
      closeProductForm();
      await loadProducts();
    } catch (err) {
      showNotice(err.message, "error");
    } finally {
      saveProductBtn.disabled = false;
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch (_err) {
      // Redirect home even if session already expired.
    }
    window.location.href = "/";
  });

  (async function init() {
    try {
      await loadMe();
      await refreshAll();
    } catch (_err) {
      // Redirect handled by apiFetch on 401.
    }
  })();
})();
