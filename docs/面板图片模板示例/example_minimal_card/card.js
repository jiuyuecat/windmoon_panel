/**
 * 最小示例模板的页面逻辑
 * ==========================
 * 1. 从宿主注入的 __internal_get_context 取渲染上下文；
 * 2. 从 /template/api/<包id>/options 读模板自己的配置；
 * 3. 从 /template/api/<包id>/placeholder 解析 PAPI 变量；
 * 4. 把卡片的实际宽高报给宿主（__internal_set_viewport）。
 *
 * 直接在浏览器里打开 card.html（没有宿主）时会用假数据，便于调样式。
 */
(async function () {
  "use strict";

  // 从 /template/proxy/<包id>/... 提取包 id（正则兼容反向代理子路径）
  const matched = location.pathname.match(/\/template\/proxy\/([^/]+)\//);
  const PID = matched ? decodeURIComponent(matched[1]) : "";

  // ---- 1. 渲染上下文 ----
  const hasHost = typeof window.__internal_get_context === "function";
  let ctx = null;
  if (hasHost) {
    try {
      ctx = JSON.parse(await window.__internal_get_context());
    } catch (e) {
      ctx = null;
    }
  }
  if (!ctx) {
    // 设置页预览 / 本地直接打开：给一份假数据
    ctx = {
      type: "preview",
      is_bind: true,
      first_player_name: "Steve",
      player_name_list: ["Steve"],
      server_name: "示例服",
      from_server_token: "",
    };
  }

  document.getElementById("player").textContent = ctx.first_player_name || "未绑定";
  document.getElementById("server").textContent = ctx.server_name || "未知服务器";
  document.getElementById("badge").textContent = ctx.is_bind ? "已绑定" : "未绑定";

  // ---- 2. 模板自己的配置（kvs） ----
  // GET 返回裸值；没存过时返回字面量 "{}"
  let conf = {};
  if (PID) {
    try {
      const resp = await fetch(`/template/api/${PID}/options?key=options`);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const raw = await resp.text();
      conf = raw === "{}" ? {} : JSON.parse(raw);
    } catch (e) {
      // 读不到配置不影响出图，但留一条日志便于排查
      console.warn("[示例模板] 读取配置失败：", e);
      conf = {};
    }
  }
  if (conf.color === "blue") {
    document.body.classList.add("theme-blue");
  }

  // ---- 3. 解析 PAPI 变量 ----
  // 服务器从 context.from_server_token 取；解析不出来时返回原文，不会报错
  const player = ctx.first_player_name || "";
  if (player && PID) {
    try {
      const resp = await fetch(`/template/api/${PID}/placeholder`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: "%player_name% @ %server_name%",
          playerName: player,
          context: ctx,
        }),
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const text = await resp.text();
      if (text) {
        document.getElementById("papi").textContent = text;
      }
    } catch (e) {
      document.getElementById("papi").textContent = "（PAPI 不可用）";
    }
  }

  // ---- 4. 上报实际尺寸 ----
  // 单页应用模板会据此截图；普通模板不依赖它，但上报了也没有副作用
  if (typeof window.__internal_set_viewport === "function") {
    try {
      await window.__internal_set_viewport(
        JSON.stringify({
          width: document.body.scrollWidth,
          height: document.body.scrollHeight,
        })
      );
    } catch (e) {
      /* 忽略 */
    }
  }
})();
