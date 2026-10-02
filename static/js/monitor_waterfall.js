/**
 * monitor_waterfall.js
 * Interactive Waterfall Span Timeline & Annotation Helper
 * Pure Vanilla JavaScript (zero external dependencies)
 */

(function () {
    "use strict";

    function initWaterfallTimeline() {
        const container = document.getElementById("waterfall-timeline");
        if (!container) return;

        const rows = container.querySelectorAll(".waterfall-row");
        if (!rows.length) return;

        let minStart = Infinity;
        let maxEnd = -Infinity;

        // Pass 1: compute bounds
        rows.forEach(row => {
            const start = parseFloat(row.getAttribute("data-start"));
            const end = parseFloat(row.getAttribute("data-end"));
            const dur = parseFloat(row.getAttribute("data-duration")) || 1;

            if (!isNaN(start) && start < minStart) minStart = start;
            if (!isNaN(end) && end > maxEnd) maxEnd = end;
            else if (!isNaN(start) && (start + dur / 1000) > maxEnd) {
                maxEnd = start + (dur / 1000);
            }
        });

        const totalSpanSeconds = (maxEnd > minStart) ? (maxEnd - minStart) : 1;

        // Pass 2: position and size bars
        rows.forEach(row => {
            const bar = row.querySelector(".waterfall-bar");
            if (!bar) return;

            const start = parseFloat(row.getAttribute("data-start"));
            const durMs = parseFloat(row.getAttribute("data-duration")) || 1;
            const durSec = durMs / 1000;

            let leftPercent = 0;
            if (!isNaN(start) && totalSpanSeconds > 0) {
                leftPercent = Math.max(0, Math.min(95, ((start - minStart) / totalSpanSeconds) * 100));
            }

            let widthPercent = 2;
            if (totalSpanSeconds > 0) {
                widthPercent = Math.max(2, Math.min(100 - leftPercent, (durSec / totalSpanSeconds) * 100));
            }

            bar.style.left = leftPercent.toFixed(2) + "%";
            bar.style.width = widthPercent.toFixed(2) + "%";

            // Click row to toggle drawer
            const mainRow = row.querySelector(".waterfall-row-main");
            const drawer = row.querySelector(".span-drawer");
            if (mainRow && drawer && !mainRow._waterfallBound) {
                mainRow._waterfallBound = true;
                mainRow.addEventListener("click", function (e) {
                    // Don't toggle if clicking an anchor button directly
                    if (e.target.closest(".anchor-span-btn")) return;
                    drawer.classList.toggle("is-open");
                });
            }
        });

        // Bind failure anchor shortcut buttons
        const anchorBtns = container.querySelectorAll(".anchor-span-btn");
        anchorBtns.forEach(btn => {
            if (!btn._anchorBound) {
                btn._anchorBound = true;
                btn.addEventListener("click", function (e) {
                    e.stopPropagation();
                    const spanId = btn.getAttribute("data-span-id");
                    const spanSelect = document.getElementById("annotation-span-id");
                    if (spanSelect && spanId) {
                        spanSelect.value = spanId;
                        spanSelect.focus();
                        // Flash effect on the select box
                        spanSelect.style.outline = "2px solid #6366f1";
                        setTimeout(() => {
                            spanSelect.style.outline = "";
                        }, 1200);
                    }
                });
            }
        });
    }

    // Expose toggle for dynamic tag box in annotation pane
    window.toggleNewTagBox = function () {
        const box = document.getElementById("new-tag-creation-box");
        if (box) {
            box.style.display = (box.style.display === "none" || !box.style.display) ? "block" : "none";
            if (box.style.display === "block") {
                const nameInput = document.getElementById("new-tag-name-input");
                if (nameInput) nameInput.focus();
            }
        }
    };

    // Auto-init on page load and HTMX swaps
    document.addEventListener("DOMContentLoaded", initWaterfallTimeline);
    document.addEventListener("htmx:afterSwap", function (evt) {
        // If target or any child contains waterfall-timeline
        if (evt.detail.target && evt.detail.target.querySelector("#waterfall-timeline")) {
            initWaterfallTimeline();
        }
    });

    window.initWaterfallTimeline = initWaterfallTimeline;
})();
