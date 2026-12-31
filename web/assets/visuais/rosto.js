/* ============================================================================
   JARVIS TACTICAL CLEAN HUD // SLOT "rosto"
   Uses the isolated Three.js DaniAvatar component when present in dev mode,
   or falls back cleanly to a 100% original procedural Holographic Neural Face
   (used in clean public installer builds where personal avatar files are omitted).
   ============================================================================ */
(function () {
  "use strict";

  function drawProceduralNeuralFace(ctx, p, estado, t) {
    const cx = p.x + p.w * 0.5;
    const cy = p.y + p.h * 0.48;
    const r = Math.min(p.w, p.h) * 0.28;
    const prim = (p.cores && (p.cores.destaque || p.cores.primario)) || "#00E5FF";
    const sec = (p.cores && (p.cores.secundario || p.cores.accent)) || "#00FF88";
    const lvl = Math.max(0, Math.min(1, Number(p.nivel ?? p.level ?? 0)));
    const speaking = estado === "speaking" || estado === "falando";
    const listening = estado === "listening" || estado === "ouvindo";
    const breath = 1 + Math.sin(t * 2.1) * 0.018;
    const rx = r * 0.72 * breath;
    const ry = r * 0.96 * breath;

    ctx.save();
    // Soft outer halo
    const grad = ctx.createRadialGradient(cx, cy, r * 0.1, cx, cy, r * 1.35);
    grad.addColorStop(0, speaking ? "rgba(0,255,136,0.22)" : "rgba(0,229,255,0.18)");
    grad.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 1.35, 0, Math.PI * 2);
    ctx.fill();

    // Rotating orbital telemetry ring
    ctx.strokeStyle = prim;
    ctx.globalAlpha = 0.26;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.arc(cx, cy, r * 1.12, t * 0.45, t * 0.45 + Math.PI * 1.35);
    ctx.stroke();

    // Wireframe head contour
    ctx.strokeStyle = speaking ? sec : prim;
    ctx.globalAlpha = 0.75;
    ctx.lineWidth = 1.8;
    ctx.beginPath();
    ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
    ctx.stroke();

    // Horizontal scan lines inside mask
    ctx.globalAlpha = 0.16;
    ctx.lineWidth = 1;
    for (let i = -3; i <= 3; i++) {
      const yy = cy + i * (ry * 0.24);
      const frac = Math.sqrt(Math.max(0, 1 - Math.pow((yy - cy) / ry, 2)));
      ctx.beginPath();
      ctx.moveTo(cx - rx * frac, yy);
      ctx.lineTo(cx + rx * frac, yy);
      ctx.stroke();
    }

    // Eyes with organic blink
    const blinkCycle = t % 4.6;
    const blinkOpen = blinkCycle > 4.42 ? Math.max(0.12, Math.abs(blinkCycle - 4.51) * 10) : 1;
    const eyeY = cy - ry * 0.16;
    const eyeDX = rx * 0.36;
    const eyeR = rx * (listening ? 0.13 : 0.11);
    ctx.globalAlpha = 0.92;
    ctx.fillStyle = speaking ? sec : prim;
    [-1, 1].forEach((side) => {
      ctx.beginPath();
      ctx.ellipse(cx + side * eyeDX, eyeY, eyeR * 1.25, Math.max(1.4, eyeR * 0.65 * blinkOpen), 0, 0, Math.PI * 2);
      ctx.fill();
    });

    // Subtle bridge line
    ctx.globalAlpha = 0.42;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(cx, cy - ry * 0.12);
    ctx.lineTo(cx, cy + ry * 0.16);
    ctx.stroke();

    // Voice-reactive holographic mouth bar
    const mouthY = cy + ry * 0.42;
    const mouthW = rx * 0.46;
    const amp = speaking ? 0.22 + lvl * 0.78 : (listening ? 0.14 : 0.06);
    ctx.globalAlpha = 0.9;
    ctx.strokeStyle = speaking ? sec : prim;
    ctx.lineWidth = 2.0;
    const segs = 11;
    for (let i = 0; i < segs; i++) {
      const f = i / (segs - 1);
      const x = cx - mouthW + f * mouthW * 2;
      const env = Math.sin(f * Math.PI);
      const h = (2 + env * ry * 0.26 * amp) * (0.75 + 0.25 * Math.sin(t * 16 + i * 1.1));
      ctx.beginPath();
      ctx.moveTo(x, mouthY - h * 0.5);
      ctx.lineTo(x, mouthY + h * 0.5);
      ctx.stroke();
    }

    // Caption
    ctx.globalAlpha = 0.72;
    ctx.fillStyle = prim;
    ctx.font = '600 10.5px "Segoe UI", system-ui, sans-serif';
    ctx.textAlign = "center";
    const cap = speaking ? "FALANDO" : (listening ? "OUVINDO..." : "ROSTO NEURAL · ONLINE");
    ctx.fillText(cap, cx, cy + ry + 18);
    ctx.restore();
  }

  function createRostoAdapter() {
    return {
      desenhar(ctx, p) {
        if (!ctx || !p || p.w < 10 || p.h < 10) return;
        const t = Number(p.t) || 0;
        const estado = String(p.estado || "idle");

        const viewport =
          typeof window !== "undefined" && window.DaniAvatar && typeof window.DaniAvatar.renderToCanvas === "function"
            ? window.DaniAvatar
            : null;

        if (viewport && viewport.renderToCanvas(ctx, p)) {
          return;
        }

        drawProceduralNeuralFace(ctx, p, estado, t);
      },
    };
  }

  if (typeof window !== "undefined" && window.JarvisVisuais && typeof window.JarvisVisuais.registrar === "function") {
    const hasCustom = typeof document !== "undefined" && !!document.querySelector('script[src*="dani_avatar.js"]');
    window.JarvisVisuais.registrar({
      id: "rosto",
      nome: hasCustom ? "Dani 3D (Avatar)" : "Rosto Neural",
      descricao: hasCustom
        ? "Avatar 3D da Dani (textura 4K, animação sutil e blendshapes)."
        : "Rosto holográfico procedural reativo à voz.",
      criar: createRostoAdapter,
    });
  }
})();
