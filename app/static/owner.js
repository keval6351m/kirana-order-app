(() => {
  let csrfToken = "";
  let editingProductId = null;

  const storeTitleEl = document.getElementById("store-title");
  const storeLinkTextEl = document.getElementById("store-link-text");
  const apiKeyTextEl = document.getElementById("api-key-text");
  const noticeEl = document.getElementById("notice");

  const ordersSection = document.getElementById("orders-section");
  const productsSection = document.getElementById("products-section");
  const tabOrdersBtn = document.getElementById("tab-orders");
  const tabProductsBtn = document.getElementById("tab-products");

  const ordersContainer = document.getElementById("orders-container");
  const productsContainer = document.getElementById("products-container");

  const productForm = document.getElementById("product-form");
  const toggleAddBtn = document.getElementById("toggle-add-btn");
  const cancelProductBtn = document.getElementById("cancel-product-btn");
  const saveProductBtn = document.getElementById("save-product-btn");
  const prodNameInput = document.getElementById("prod-name");
  const prodUnitInput = document.getElementById("prod-unit");
  const prodPriceInput = document.getElementById("prod-price");
  const prodStockInput = document.getElementById("prod-stock");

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

  function switchTab(tab) {
    clearNotice();
    if (tab === "products") {
      ordersSection.classList.add("hidden");
      productsSection.classList.remove("hidden");
      tabOrdersBtn.classList.remove("active");
      tabProductsBtn.classList.add("active");
      loadProducts();
    } else {
      productsSection.classList.add("hidden");
      ordersSection.classList.remove("hidden");
      tabProductsBtn.classList.remove("active");
      tabOrdersBtn.classList.add("active");
      loadOrders();
    }
  }

  function renderOrders(orders) {
    ordersContainer.replaceChildren();
    if (!orders || orders.length === 0) {
      ordersContainer.appendChild(el("div", "empty-state", "No orders yet."));
      return;
    }

    const wrap = el("div", "table-wrap");
    const table = el("table");
    const thead = el("thead");
    const headRow = el("tr");
    ["#", "Phone", "Items", "Total", "Status", "Action"].forEach((label) => {
      headRow.appendChild(el("th", "", label));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = el("tbody");
    orders.forEach((order) => {
      const tr = el("tr");
      tr.appendChild(el("td", "", String(order.order_id)));
      tr.appendChild(el("td", "", order.phone));

      const itemsSummary = (order.items || [])
        .map((it) => `${it.name} ${it.qty} ${it.unit}`)
        .join(", ");
      tr.appendChild(el("td", "", itemsSummary || "-"));
      tr.appendChild(el("td", "", `Rs ${order.total_rs}`));

      const statusTd = el("td");
      const badgeClass =
        order.status === "done"
          ? "badge badge-done"
          : order.status === "cancelled"
            ? "badge badge-cancelled"
            : "badge badge-new";
      statusTd.appendChild(el("span", badgeClass, order.status));
      tr.appendChild(statusTd);

      const actionTd = el("td");
      if (order.status === "new") {
        const doneBtn = el("button", "btn btn-sm", "Mark done");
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

  function renderProducts(products) {
    productsContainer.replaceChildren();
    if (!products || products.length === 0) {
      productsContainer.appendChild(
        el("div", "empty-state", "No products yet. Click '+ Add product' to add your first item.")
      );
      return;
    }

    const grid = el("div", "products-grid");
    products.forEach((product) => {
      const card = el("div", "product-card");
      card.appendChild(el("div", "product-title", `${product.name} (${product.unit})`));

      const meta = el("div", "product-meta", `Rs ${product.price_rs} | stock ${product.stock}`);
      card.appendChild(meta);

      const stockNum = Number(product.stock);
      if (!Number.isNaN(stockNum) && stockNum <= 5) {
        card.appendChild(el("span", "badge badge-low", `LOW: ${product.stock}`));
      }

      const editBtn = el("button", "btn-outline", "Edit");
      editBtn.type = "button";
      editBtn.addEventListener("click", () => {
        editingProductId = product.id;
        prodNameInput.value = product.name;
        prodUnitInput.value = product.unit;
        prodPriceInput.value = product.price_rs;
        prodStockInput.value = product.stock;
        saveProductBtn.textContent = "Update product";
        productForm.classList.remove("hidden");
        prodNameInput.focus();
      });
      card.appendChild(editBtn);

      grid.appendChild(card);
    });
    productsContainer.appendChild(grid);
  }

  function closeProductForm() {
    editingProductId = null;
    productForm.reset();
    saveProductBtn.textContent = "Save product";
    productForm.classList.add("hidden");
  }

  async function loadMe() {
    const me = await apiFetch("/api/owner/me");
    csrfToken = me.csrf_token;
    storeTitleEl.textContent = me.name;
    storeLinkTextEl.textContent = `${window.location.origin}${me.store_link}`;
    apiKeyTextEl.textContent = me.api_key;
  }

  async function loadOrders() {
    try {
      const data = await apiFetch("/api/orders");
      renderOrders(data.orders);
    } catch (err) {
      showNotice(err.message, "error");
    }
  }

  async function loadProducts() {
    try {
      const data = await apiFetch("/api/products");
      renderProducts(data.products);
    } catch (err) {
      showNotice(err.message, "error");
    }
  }

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      showNotice(`${label} copied.`, "success");
    } catch (_err) {
      showNotice(`Copy failed. Please copy ${label} manually.`, "error");
    }
  }

  tabOrdersBtn.addEventListener("click", () => switchTab("orders"));
  tabProductsBtn.addEventListener("click", () => switchTab("products"));
  document.getElementById("refresh-orders-btn").addEventListener("click", loadOrders);

  document.getElementById("copy-link-btn").addEventListener("click", () => {
    copyText(storeLinkTextEl.textContent, "Customer link");
  });
  document.getElementById("copy-key-btn").addEventListener("click", () => {
    copyText(apiKeyTextEl.textContent, "API key");
  });

  toggleAddBtn.addEventListener("click", () => {
    clearNotice();
    if (!productForm.classList.contains("hidden") && editingProductId === null) {
      closeProductForm();
      return;
    }
    editingProductId = null;
    productForm.reset();
    saveProductBtn.textContent = "Save product";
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
      // Redirect to login even if session already expired.
    }
    window.location.href = "/login";
  });

  (async function init() {
    try {
      await loadMe();
      await loadOrders();
    } catch (_err) {
      // Redirect handled by apiFetch on 401.
    }
  })();
})();
