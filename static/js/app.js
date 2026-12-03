/* 모아온 공통 스크립트 */
(function () {
  "use strict";

  // 확인이 필요한 동작
  document.addEventListener("submit", function (e) {
    var form = e.target;
    var msg = form.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) {
      e.preventDefault();
    }
  });

  // 복사 버튼
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    var text = btn.getAttribute("data-copy");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        var old = btn.textContent;
        btn.textContent = "복사됨";
        setTimeout(function () { btn.textContent = old; }, 1500);
      });
    } else {
      window.prompt("아래 주소를 복사해 주세요.", text);
    }
  });

  // 문자 바이트 계산 (EUC-KR: 한글 2바이트)
  function eucBytes(text) {
    var n = 0;
    for (var i = 0; i < text.length; i++) {
      var code = text.charCodeAt(i);
      n += (code < 128 ? 1 : 2);
    }
    return n;
  }
  function updateSmsCounter(el) {
    var target = document.querySelector(el.getAttribute("data-sms-count"));
    if (!target) return;
    var bytes = eucBytes(el.value || "");
    var type = bytes <= 90 ? "SMS" : (bytes <= 2000 ? "LMS" : "너무 김");
    target.textContent = bytes + "바이트 · " + type;
    target.className = "small " + (bytes > 2000 ? "badge danger" : "muted");
  }
  document.querySelectorAll("[data-sms-body]").forEach(function (el) {
    updateSmsCounter(el);
    el.addEventListener("input", function () { updateSmsCounter(el); });
  });

  // 연락처 선택 가져오기 (선택한 연락처만 서버로 전송)
  var selectedContacts = [];
  function renderContacts() {
    var box = document.getElementById("contact-list");
    var hidden = document.getElementById("contacts-json");
    if (!box || !hidden) return;
    box.innerHTML = "";
    if (!selectedContacts.length) {
      box.innerHTML = '<p class="muted small">선택한 연락처가 없습니다.</p>';
      hidden.value = "";
      return;
    }
    selectedContacts.forEach(function (c, idx) {
      var row = document.createElement("div");
      row.className = "row between";
      row.style.padding = ".45rem 0";
      row.style.borderBottom = "1px solid #e5e7eb";
      var label = document.createElement("span");
      label.textContent = (c.name || "이름 없음") + " · " + (c.phone || "");
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn small";
      btn.textContent = "빼기";
      btn.addEventListener("click", function () {
        selectedContacts.splice(idx, 1);
        renderContacts();
      });
      row.appendChild(label);
      row.appendChild(btn);
      box.appendChild(row);
    });
    hidden.value = JSON.stringify(selectedContacts);
    var count = document.getElementById("contact-count");
    if (count) count.textContent = selectedContacts.length + "명 선택";
  }
  var picker = document.getElementById("contact-picker");
  if (picker) {
    picker.addEventListener("click", async function () {
      if (!("contacts" in navigator) || !navigator.contacts || !navigator.contacts.select) {
        alert("이 브라우저에서는 연락처 선택을 지원하지 않습니다. 삼성 인터넷 대신 Chrome에서 열거나, 엑셀 파일로 등록해 주세요.");
        return;
      }
      try {
        var props = ["name", "tel"];
        var opts = { multiple: true };
        var picked = await navigator.contacts.select(props, opts);
        picked.forEach(function (p) {
          var name = p.name && p.name.length ? p.name[0] : "";
          var tel = p.tel && p.tel.length ? p.tel[0] : "";
          if (tel) selectedContacts.push({ name: name, phone: tel });
        });
        renderContacts();
      } catch (err) {
        if (err && err.name !== "AbortError") {
          alert("연락처를 불러오지 못했습니다. 권한을 확인해 주세요.");
        }
      }
    });
  }
  renderContacts();

  // 주문 옵션 렌더링
  var productSelect = document.getElementById("product-select");
  var optionsBox = document.getElementById("product-options");
  if (productSelect && optionsBox && window.MOAON_PRODUCTS) {
    var products = window.MOAON_PRODUCTS;
    function productById(id) {
      return products.find(function (p) { return String(p.id) === String(id); });
    }
    function renderOptions() {
      var p = productById(productSelect.value);
      optionsBox.innerHTML = "";
      if (!p || !p.options_list || !p.options_list.length) return;
      p.options_list.forEach(function (def, i) {
        var wrap = document.createElement("div");
        wrap.className = "field";
        var label = document.createElement("label");
        label.textContent = def.name;
        var sel = document.createElement("select");
        sel.name = "opt_" + i;
        def.choices.forEach(function (choice) {
          var opt = document.createElement("option");
          opt.value = choice.label;
          opt.textContent = choice.label + (choice.price ? " (+" + choice.price.toLocaleString() + "원)" : "");
          sel.appendChild(opt);
        });
        wrap.appendChild(label);
        wrap.appendChild(sel);
        optionsBox.appendChild(wrap);
      });
      updateTotal();
    }
    function updateTotal() {
      var p = productById(productSelect.value);
      var qtyEl = document.getElementById("qty");
      var totalEl = document.getElementById("order-total");
      if (!p || !qtyEl || !totalEl) return;
      var extra = 0;
      optionsBox.querySelectorAll("select").forEach(function (sel) {
        var def = p.options_list.filter(function (d) { return d.name === sel.previousSibling.textContent; })[0];
        if (def) {
          var choice = def.choices.filter(function (c) { return c.label === sel.value; })[0];
          if (choice) extra += Number(choice.price || 0);
        }
      });
      var qty = parseInt(qtyEl.value || "1", 10);
      totalEl.textContent = ((Number(p.price) + extra) * qty).toLocaleString() + "원";
    }
    productSelect.addEventListener("change", renderOptions);
    var qtyEl = document.getElementById("qty");
    if (qtyEl) qtyEl.addEventListener("input", updateTotal);
    optionsBox.addEventListener("change", updateTotal);
    renderOptions();
  }

  // 권한 기본값 채우기
  var roleSelect = document.getElementById("staff-role");
  if (roleSelect) {
    var defaults = window.MOAON_ROLE_DEFAULTS || {};
    roleSelect.addEventListener("change", function () {
      var perms = defaults[roleSelect.value] || [];
      document.querySelectorAll("input[name=permissions]").forEach(function (cb) {
        cb.checked = perms.indexOf(cb.value) !== -1;
      });
    });
  }

  // QR 인쇄
  document.querySelectorAll("[data-print]").forEach(function (btn) {
    btn.addEventListener("click", function () { window.print(); });
  });

  // 자동 닫힘: 성공/정보 메시지는 6초 뒤 사라짐
  setTimeout(function () {
    document.querySelectorAll(".flash.success, .flash.info").forEach(function (el) {
      el.style.transition = "opacity .4s";
      el.style.opacity = "0";
      setTimeout(function () { el.remove(); }, 450);
    });
  }, 6000);
})();
