/**
 * Ludo India - WebRTC Live Voice & Friend Voice Note Manager
 * Zero-cost peer-to-peer WebRTC audio mesh + MediaRecorder voice clips.
 */
class VoiceManager {
    constructor(sendSignalFn, onSpeakingFn, onStateChangeFn) {
        this.sendSignal = sendSignalFn;
        this.onSpeaking = onSpeakingFn;
        this.onStateChange = onStateChangeFn;

        this.inVoiceRoom = false;
        this.isMuted = false;
        this.micAvailable = true;
        this.localStream = null;
        this.peers = {}; // peerId -> { pc, audioEl }

        // Speaking detector
        this.audioCtx = null;
        this.analyser = null;
        this.speakingInterval = null;
        this.currentlySpeaking = false;

        // Voice Note Recorder (Friends DM)
        this.mediaRecorder = null;
        this.recordedChunks = [];
        this.recordStream = null;
        this.isRecordingNote = false;
        this.recordTimer = null;
    }

    async joinRoom(existingPeers = []) {
        if (this.inVoiceRoom) return;
        this.inVoiceRoom = true;
        this.isMuted = false;

        try {
            this.localStream = await navigator.mediaDevices.getUserMedia({
                audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
            });
            this.micAvailable = true;
            this._startSpeakingMonitor(this.localStream);
        } catch (err) {
            console.warn('Microphone access denied/unavailable, entering listen-only mode:', err);
            this.localStream = null;
            this.micAvailable = false;
            this.isMuted = true;
        }

        if (this.onStateChange) this.onStateChange();

        // Newly joined peer initiates WebRTC offers to all existing voice peers
        for (const peer of existingPeers) {
            await this._createPeerConnection(peer.peerId, true);
        }
    }

    leaveRoom() {
        if (!this.inVoiceRoom) return;
        this.inVoiceRoom = false;
        this.isMuted = false;

        this._stopSpeakingMonitor();

        if (this.localStream) {
            this.localStream.getTracks().forEach(t => t.stop());
            this.localStream = null;
        }

        Object.keys(this.peers).forEach(peerId => this._closePeer(peerId));
        this.peers = {};

        if (this.onStateChange) this.onStateChange();
    }

    toggleMute() {
        if (!this.inVoiceRoom) return false;
        if (!this.localStream) {
            return true; // Listen-only
        }
        this.isMuted = !this.isMuted;
        this.localStream.getAudioTracks().forEach(track => {
            track.enabled = !this.isMuted;
        });
        if (this.isMuted && this.currentlySpeaking) {
            this.currentlySpeaking = false;
            if (this.onSpeaking) this.onSpeaking(false);
        }
        if (this.onStateChange) this.onStateChange();
        return this.isMuted;
    }

    async handlePeerJoined(peerId) {
        if (!this.inVoiceRoom) return;
        // Existing peer waits for incoming offer from newly joined peer
        await this._createPeerConnection(peerId, false);
    }

    handlePeerLeft(peerId) {
        this._closePeer(peerId);
    }

    async handleSignal(fromId, signal) {
        if (!this.inVoiceRoom) return;
        let entry = this.peers[fromId];
        if (!entry) {
            entry = await this._createPeerConnection(fromId, false);
        }
        const pc = entry.pc;

        try {
            if (signal.sdp) {
                await pc.setRemoteDescription(new RTCSessionDescription(signal.sdp));
                if (signal.sdp.type === 'offer') {
                    const answer = await pc.createAnswer();
                    await pc.setLocalDescription(answer);
                    this.sendSignal(fromId, { sdp: pc.localDescription });
                }
            } else if (signal.candidate) {
                await pc.addIceCandidate(new RTCIceCandidate(signal.candidate));
            }
        } catch (err) {
            console.error('WebRTC signal error:', err);
        }
    }

    async _createPeerConnection(peerId, initiator) {
        if (this.peers[peerId]) return this.peers[peerId];

        const pc = new RTCPeerConnection({
            iceServers: [{ urls: 'stun:stun.l.google.com:19302' }]
        });

        const entry = { pc, audioEl: null };
        this.peers[peerId] = entry;

        if (this.localStream) {
            this.localStream.getTracks().forEach(track => pc.addTrack(track, this.localStream));
        } else {
            // Listen-only transceiver
            pc.addTransceiver('audio', { direction: 'recvonly' });
        }

        pc.onicecandidate = (event) => {
            if (event.candidate) {
                this.sendSignal(peerId, { candidate: event.candidate });
            }
        };

        pc.ontrack = (event) => {
            if (!entry.audioEl) {
                const audio = document.createElement('audio');
                audio.autoplay = true;
                audio.playsInline = true;
                audio.srcObject = event.streams[0];
                const container = document.getElementById('remote-audio-container');
                if (container) container.appendChild(audio);
                entry.audioEl = audio;
            }
        };

        if (initiator) {
            try {
                const offer = await pc.createOffer();
                await pc.setLocalDescription(offer);
                this.sendSignal(peerId, { sdp: pc.localDescription });
            } catch (err) {
                console.error('Offer creation failed:', err);
            }
        }

        return entry;
    }

    _closePeer(peerId) {
        const entry = this.peers[peerId];
        if (!entry) return;
        try {
            entry.pc.close();
        } catch (_) {}
        if (entry.audioEl && entry.audioEl.parentNode) {
            entry.audioEl.parentNode.removeChild(entry.audioEl);
        }
        delete this.peers[peerId];
    }

    _startSpeakingMonitor(stream) {
        try {
            const AudioCtx = window.AudioContext || window.webkitAudioContext;
            this.audioCtx = new AudioCtx();
            const source = this.audioCtx.createMediaStreamSource(stream);
            this.analyser = this.audioCtx.createAnalyser();
            this.analyser.fftSize = 256;
            source.connect(this.analyser);

            const dataArr = new Uint8Array(this.analyser.frequencyBinCount);
            this.speakingInterval = setInterval(() => {
                if (this.isMuted || !this.analyser) return;
                this.analyser.getByteFrequencyData(dataArr);
                const avg = dataArr.reduce((a, b) => a + b, 0) / dataArr.length;
                const speaking = avg > 14;
                if (speaking !== this.currentlySpeaking) {
                    this.currentlySpeaking = speaking;
                    if (this.onSpeaking) this.onSpeaking(speaking);
                }
            }, 250);
        } catch (err) {
            console.warn('Speaking monitor unavailable:', err);
        }
    }

    _stopSpeakingMonitor() {
        if (this.speakingInterval) {
            clearInterval(this.speakingInterval);
            this.speakingInterval = null;
        }
        if (this.currentlySpeaking) {
            this.currentlySpeaking = false;
            if (this.onSpeaking) this.onSpeaking(false);
        }
        if (this.audioCtx) {
            try { this.audioCtx.close(); } catch (_) {}
            this.audioCtx = null;
        }
        this.analyser = null;
    }

    /* ------------------- FRIEND VOICE NOTE RECORDER ------------------- */
    async startRecordingNote(onRecordedCallback, onAutoStopUiCallback) {
        if (this.isRecordingNote) return;
        try {
            this.recordStream = await navigator.mediaDevices.getUserMedia({ audio: true });
            this.recordedChunks = [];
            this.mediaRecorder = new MediaRecorder(this.recordStream);
            this.isRecordingNote = true;

            this.mediaRecorder.ondataavailable = (e) => {
                if (e.data && e.data.size > 0) {
                    this.recordedChunks.push(e.data);
                }
            };

            this.mediaRecorder.onstop = () => {
                this.isRecordingNote = false;
                if (this.recordTimer) {
                    clearTimeout(this.recordTimer);
                    this.recordTimer = null;
                }
                if (this.recordStream) {
                    this.recordStream.getTracks().forEach(t => t.stop());
                    this.recordStream = null;
                }
                if (onAutoStopUiCallback) onAutoStopUiCallback();

                if (this.recordedChunks.length > 0) {
                    const blob = new Blob(this.recordedChunks, { type: this.mediaRecorder.mimeType || 'audio/webm' });
                    const reader = new FileReader();
                    reader.onloadend = () => {
                        if (onRecordedCallback) onRecordedCallback(reader.result);
                    };
                    reader.readAsDataURL(blob);
                }
            };

            this.mediaRecorder.start();
            // Auto-stop after 12 seconds to keep clip crisp and lightweight
            this.recordTimer = setTimeout(() => {
                if (this.isRecordingNote) this.stopRecordingNote();
            }, 12000);
            return true;
        } catch (err) {
            this.isRecordingNote = false;
            alert('Microphone permission is required to record voice notes.');
            return false;
        }
    }

    stopRecordingNote() {
        if (this.mediaRecorder && this.mediaRecorder.state !== 'inactive') {
            this.mediaRecorder.stop();
        }
    }
}

window.VoiceManager = VoiceManager;
