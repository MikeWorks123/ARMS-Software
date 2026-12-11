(() => {
    const invitation = document.querySelector("[data-invite-open]");
    if (invitation) {
        const token = window.location.hash.slice(1);
        if (/^[A-Za-z0-9_-]{43}$/.test(token)) {
            const field = invitation.elements.invite_token;
            field.value = token;
            field.type = "hidden";
            field.closest("label").hidden = true;
            history.replaceState(null, "", window.location.pathname);
        }
    }

    const copy = document.querySelector("[data-copy]");
    const copySource = document.querySelector("[data-copy-source]");
    const copyStatus = document.querySelector("[data-copy-status]");
    if (copy && copySource && copyStatus) {
        copy.addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(copySource.value);
                copyStatus.textContent = "Invitation link copied.";
            } catch {
                copySource.focus();
                copySource.select();
                copyStatus.textContent = "Copy the selected invitation link.";
            }
        });
    }

    const scan = document.querySelector("[data-scan-form]");
    if (!scan || !("BarcodeDetector" in window) || !navigator.mediaDevices?.getUserMedia) return;
    const button = scan.querySelector("[data-open-camera]");
    const preview = scan.querySelector("[data-camera-preview]");
    const status = scan.querySelector("[data-camera-status]");
    let stream;
    let timer;

    function stop() {
        clearTimeout(timer);
        stream?.getTracks().forEach((track) => track.stop());
        stream = undefined;
        preview.srcObject = null;
        preview.hidden = true;
        button.textContent = "Use camera";
    }

    BarcodeDetector.getSupportedFormats().then((formats) => {
        button.hidden = !formats.includes("qr_code");
    }).catch(() => { button.hidden = true; });
    window.addEventListener("pagehide", stop);
    button.addEventListener("click", async () => {
        if (stream) {
            stop();
            status.hidden = true;
            return;
        }
        try {
            stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
            preview.srcObject = stream;
            preview.hidden = false;
            await preview.play();
            const detector = new BarcodeDetector({ formats: ["qr_code"] });
            button.textContent = "Stop camera";
            status.hidden = false;
            status.textContent = "Show the participant's QR pass to the camera.";
            async function poll() {
                if (!stream) return;
                try {
                    const tokens = await detector.detect(preview);
                    const match = tokens.find((entry) => /^[0-9]{16}$/.test(entry.rawValue));
                    if (match) {
                        scan.elements.checkin_code.value = match.rawValue;
                        stop();
                        scan.requestSubmit();
                        return;
                    }
                    timer = setTimeout(poll, 250);
                } catch {
                    stop();
                    status.textContent = "Enter the attendance code or use a scanning device.";
                }
            }
            await poll();
        } catch {
            stop();
            status.hidden = false;
            status.textContent = "Camera unavailable. Enter the attendance code or use a scanning device.";
        }
    });
})();
