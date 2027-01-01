(() => {
    const COLORS = ["#1db954", "#4ade80", "#facc15", "#38bdf8", "#f472b6", "#ffffff"];

    function prefersReducedMotion() {
        return Boolean(
            window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
        );
    }

    function launchConfetti(options = {}) {
        if (prefersReducedMotion()) return;
        const isMobile = Boolean(
            (window.matchMedia && window.matchMedia("(pointer: coarse)").matches) ||
            window.innerWidth <= 768
        );
        const lowCore =
            typeof navigator.hardwareConcurrency === "number" &&
            navigator.hardwareConcurrency <= 4;
        const rawCount = options.count || 70;
        const count = Math.max(14, Math.round(rawCount * (lowCore ? 0.55 : isMobile ? 0.75 : 1)));
        const durationMs = options.durationMs || 2600;
        const originY = typeof options.originY === "number" ? options.originY : 0.35;

        const canvas = document.createElement("canvas");
        canvas.className = "confetti-canvas";
        canvas.setAttribute("aria-hidden", "true");
        const dpr = isMobile ? 1 : Math.min(window.devicePixelRatio || 1, 2);
        const width = window.innerWidth;
        const height = window.innerHeight;
        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
        document.body.appendChild(canvas);

        const ctx = canvas.getContext("2d");
        if (!ctx) {
            canvas.remove();
            return;
        }
        ctx.scale(dpr, dpr);

        const particles = Array.from({ length: count }, () => {
            const angle = -Math.PI / 2 + (Math.random() - 0.5) * 1.65;
            const speed = 5 + Math.random() * 9.5;
            return {
                x: width * (0.25 + Math.random() * 0.5),
                y: height * originY,
                vx: Math.cos(angle) * speed,
                vy: Math.sin(angle) * speed - 2,
                size: 5 + Math.random() * 5,
                aspect: 0.45 + Math.random() * 0.55,
                color: COLORS[Math.floor(Math.random() * COLORS.length)],
                rotation: Math.random() * Math.PI * 2,
                vRot: (Math.random() - 0.5) * 0.24,
                drag: 0.985,
                gravity: 0.24 + Math.random() * 0.08,
            };
        });

        const start = performance.now();
        function frame(now) {
            const elapsed = now - start;
            const progress = Math.min(1, elapsed / durationMs);
            ctx.clearRect(0, 0, width, height);

            const alpha = progress > 0.7 ? Math.max(0, 1 - (progress - 0.7) / 0.3) : 1;
            ctx.globalAlpha = alpha;

            for (const p of particles) {
                p.vx *= p.drag;
                p.vy = p.vy * p.drag + p.gravity;
                p.x += p.vx;
                p.y += p.vy;
                p.rotation += p.vRot;

                ctx.save();
                ctx.translate(p.x, p.y);
                ctx.rotate(p.rotation);
                ctx.fillStyle = p.color;
                ctx.fillRect(-p.size / 2, (-p.size * p.aspect) / 2, p.size, p.size * p.aspect);
                ctx.restore();
            }

            if (elapsed < durationMs) {
                requestAnimationFrame(frame);
            } else {
                canvas.remove();
            }
        }

        requestAnimationFrame(frame);
    }

    window.SRConfetti = { launch: launchConfetti };
})();
