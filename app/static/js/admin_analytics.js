(() => {
    const paintCharts = [];
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");

    function chartColors(frame, swatches) {
        const frameStyle = getComputedStyle(frame);
        return {
            axis: frameStyle.color,
            grid: frameStyle.borderTopColor,
            series: swatches.map(swatch => getComputedStyle(swatch).backgroundColor),
        };
    }

    function scaleFor(series, digits) {
        const max = Math.max(0, ...series.flatMap(row => row.values));
        const roughStep = max / 5;
        const magnitude = 10 ** Math.floor(Math.log10(roughStep || 1));
        const step = Math.max(digits ? 0.1 : 1,
            ([1, 2, 5, 10].find(value => value * magnitude >= roughStep) || 10) * magnitude);
        const ticks = Math.max(1, Math.ceil(max / step));
        return { step, ticks, max: step * ticks };
    }

    function fitLabel(ctx, label, width) {
        if (ctx.measureText(label).width <= width) return label;
        let text = label;
        while (text && ctx.measureText(text + "…").width > width) text = text.slice(0, -1);
        return text + "…";
    }

    function text(ctx, label, x, y, color, align = "center") {
        ctx.textBaseline = "middle";
        ctx.textAlign = align;
        ctx.fillStyle = color;
        ctx.fillText(label, x, y);
    }

    function gridLine(ctx, x1, y1, x2, y2, color) {
        ctx.strokeStyle = color;
        ctx.lineWidth = 1;
        ctx.setLineDash([]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x2, y2);
        ctx.stroke();
    }

    function drawVertical(ctx, width, height, data, scale, format, colors) {
        const right = width - 12;
        const bottom = height - 25;
        const top = 12;
        const left = Math.max(29,
            ...Array.from({length: scale.ticks + 1}, (_, i) => ctx.measureText(format(i * scale.step)).width + 9));
        const cell = (right - left) / data.labels.length;
        const x = index => left + cell * (index + .5);
        const y = value => bottom - (bottom - top) * value / scale.max;

        for (let i = 0; i <= scale.ticks; i++) {
            const val = i * scale.step;
            gridLine(ctx, left, y(val), right, y(val), colors.grid);
            text(ctx, format(val), left - 7, y(val), colors.axis, "right");
        }
        const labelsEvery = data.labels.length > 8 && cell < 32 ? 2 : 1;
        data.labels.forEach((label, i) => {
            if (i % labelsEvery === 0) text(ctx, fitLabel(ctx, label, cell * labelsEvery), x(i), bottom + 14, colors.axis);
        });

        const barWidth = Math.min(30, cell * .7 / data.series.length);
        data.series.forEach((series, index) => {
            const color = colors.series[index] || colors.axis;
            ctx.fillStyle = color;
            if (data.kind === "line") {
                ctx.strokeStyle = color;
                ctx.lineWidth = 2.5;
                ctx.setLineDash(index ? [5, 3] : []);
                ctx.beginPath();
                series.values.forEach((value, i) => {
                    if (i === 0) ctx.moveTo(x(i), y(value));
                    else ctx.lineTo(x(i), y(value));
                });
                ctx.stroke();
                ctx.setLineDash([]);
                series.values.forEach((value, i) => {
                    ctx.beginPath();
                    ctx.arc(x(i), y(value), 3, 0, 2 * Math.PI);
                    ctx.fill();
                });
            } else {
                series.values.forEach((value, i) => {
                    const barX = x(i) + (index - data.series.length / 2) * barWidth;
                    ctx.fillRect(barX + 1, y(value), Math.max(1, barWidth - 2), bottom - y(value));
                });
            }
        });
        return (xCoord, yCoord) => xCoord < left || xCoord > right || yCoord > bottom + 22
            ? -1 : Math.min(data.labels.length - 1, Math.floor((xCoord - left) / cell));
    }

    function drawHorizontal(ctx, width, height, data, scale, format, colors) {
        const right = width - 17;
        const bottom = height - 25;
        const top = 7;
        const left = Math.min(width * .36, 105);
        const rowHeight = (bottom - top) / data.labels.length;
        const x = value => left + (right - left) * value / scale.max;

        for (let i = 0; i <= scale.ticks; i++) {
            const value = i * scale.step;
            gridLine(ctx, x(value), top, x(value), bottom, colors.grid);
            text(ctx, format(value), x(value), bottom + 14, colors.axis);
        }
        data.labels.forEach((label, i) => {
            const center = top + rowHeight * (i + .5);
            text(ctx, fitLabel(ctx, label, left - 9), left - 7, center, colors.axis, "right");
            ctx.fillStyle = colors.series[0] || colors.axis;
            const barHeight = Math.min(20, rowHeight * .59);
            ctx.fillRect(left, center - barHeight / 2, x(data.series[0].values[i]) - left, barHeight);
        });
        return (xCoord, yCoord) => xCoord < left || xCoord > right || yCoord < top || yCoord >= bottom
            ? -1 : Math.floor((yCoord - top) / rowHeight);
    }

    for (const script of document.querySelectorAll(".chart-data")) {
        const figure = script.closest("figure");
        const frame = figure.querySelector(".chart-frame");
        const swatches = [...figure.querySelectorAll(".chart-swatch")];
        const canvas = frame.querySelector("canvas");
        const tooltip = frame.querySelector(".chart-tooltip");
        const ctx = canvas.getContext("2d");
        if (!ctx) continue;

        const data = JSON.parse(script.textContent);
        data.series.forEach(series => { series.values = series.values.map(Number); });
        const scale = scaleFor(data.series, data.digits);
        const format = new Intl.NumberFormat(undefined, {maximumFractionDigits: data.digits}).format;
        const tickFormat = new Intl.NumberFormat(undefined, {
            maximumFractionDigits: data.digits, notation: scale.max >= 10000 ? "compact" : "standard"
        }).format;
        frame.hidden = false;
        let locate = () => -1;

        const paint = () => {
            const width = frame.clientWidth;
            const height = frame.clientHeight;
            if (width < 60 || !height) return;
            const ratio = window.devicePixelRatio || 1;
            canvas.width = Math.round(width * ratio);
            canvas.height = Math.round(height * ratio);
            ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
            const font = getComputedStyle(figure).fontFamily;
            ctx.font = "11px " + font;
            const colors = chartColors(frame, swatches);
            tooltip.hidden = true;
            locate = data.kind === "bar"
                ? drawHorizontal(ctx, width, height, data, scale, tickFormat, colors)
                : drawVertical(ctx, width, height, data, scale, tickFormat, colors);
        };

        new ResizeObserver(paint).observe(frame);
        paintCharts.push(paint);
        paint();
        canvas.addEventListener("pointermove", event => {
            const bounds = canvas.getBoundingClientRect();
            const x = event.clientX - bounds.left;
            const y = event.clientY - bounds.top;
            const index = locate(x, y);
            if (index < 0) {
                tooltip.hidden = true;
                return;
            }
            tooltip.textContent = [data.labels[index], ...data.series.map(
                series => series.label + ": " + format(series.values[index]))].join("\n");
            tooltip.hidden = false;
            tooltip.style.left = Math.max(4, Math.min(x + 9, bounds.width - tooltip.offsetWidth - 4)) + "px";
            tooltip.style.top = Math.max(3, y - tooltip.offsetHeight - 8) + "px";
        });
        canvas.addEventListener("pointerleave", () => { tooltip.hidden = true; });
    }

    if (paintCharts.length) {
        let update;
        const repaint = () => {
            cancelAnimationFrame(update);
            update = requestAnimationFrame(() => paintCharts.forEach(paint => paint()));
        };
        new MutationObserver(repaint).observe(document.documentElement, {
            attributes: true,
            attributeFilter: ["data-theme"],
        });
        systemTheme.addEventListener("change", repaint);
    }
})();
