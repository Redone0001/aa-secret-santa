(() => {
    const app = document.querySelector("[data-ss-clock]");
    if (!app) return;

    const serverTime = Date.parse(app.dataset.ssClock);
    if (!Number.isFinite(serverTime)) return;

    const start = performance.now();
    const countdowns = Array.from(app.querySelectorAll("[data-ss-countdown]"), (card) => ({
        deadline: Date.parse(card.querySelector("[data-ss-deadline]")?.dateTime),
        label: card.querySelector("[data-ss-remaining]"),
        refresh: card.hasAttribute("data-ss-refresh"),
    })).filter(({ deadline, label }) => Number.isFinite(deadline) && label);
    if (!countdowns.length) return;

    function formatRemaining(seconds) {
        if (seconds < 60) return `${seconds}s left`;

        const days = Math.floor(seconds / 86400);
        const hours = Math.floor((seconds % 86400) / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);
        const parts = [];
        if (days) parts.push(`${days}d`);
        if (hours) parts.push(`${hours}h`);
        if (minutes) parts.push(`${minutes}m`);
        return `${parts.join(" ")} left`;
    }

    function update() {
        const now = serverTime + performance.now() - start;
        let active = false;
        for (const { deadline, label, refresh } of countdowns) {
            const seconds = Math.ceil((deadline - now) / 1000);
            if (seconds > 0) {
                label.textContent = formatRemaining(seconds);
                active = true;
            } else {
                label.textContent = "Signups closed";
                if (refresh) {
                    window.clearInterval(timer);
                    window.setTimeout(() => window.location.reload(), 1000);
                    break;
                }
            }
        }
        if (!active) window.clearInterval(timer);
    }

    for (const { label } of countdowns) label.hidden = false;
    const timer = window.setInterval(update, 1000);
    update();
})();
