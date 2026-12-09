/**
 * Desi Ludo - Indian Multiplayer App Controller
 * Manages WebSockets, UI Views, State Lobby, Ready System, and Ludo Gameplay
 */

class DesiLudoApp {
    constructor() {
        this.socket = null;
        this.boardRenderer = null;
        this.currentView = 'view-home';

        // User State
        const savedAccId = localStorage.getItem('desi_account_id') || null;
        const savedName = localStorage.getItem('desi_user_name') || 'Guest Player';
        const savedToken = localStorage.getItem('desi_session_token') || null;
        const savedEmail = localStorage.getItem('desi_email') || '';
        const savedLoggedIn = localStorage.getItem('desi_logged_in') === 'true' && Boolean(savedAccId);

        this.user = {
            id: null,
            accountId: savedAccId,
            sessionToken: savedToken,
            email: savedEmail,
            name: savedName,
            isLoggedIn: savedLoggedIn,
            coins: parseInt(localStorage.getItem('desi_coins') || '500', 10),
            state: localStorage.getItem('desi_state') || 'All India',
            freeVoiceChats: parseInt(localStorage.getItem('desi_voice_quota') || '3', 10),
            freeTextChats: parseInt(localStorage.getItem('desi_text_quota') || '5', 10),
            dailyTextsLeft: 20,
            dailyVoicesLeft: 5
        };
        this.authConfig = { googleEnabled: false, googleClientId: '', emailDeliveryConfigured: false };
        this.pendingOtpEmail = '';
        this.openArenaAfterAuth = false;

        // Current Lobby, Game & Friends State
        this.selectedState = 'All India';
        this.selectedPool = 100;
        this.privateMaxPlayers = 2;
        this.privatePool = 100;
        this.currentLobby = null;
        this.currentGameState = null;
        this.lobbyCountdownInterval = null;
        this.isUserReady = false;
        this.updateQueue = Promise.resolve();
        this.diceAnimInterval = null;
        this.speakingPlayers = {};
        this.friendsState = { friends: [], incomingRequests: [], outgoingRequests: [], onlineUsers: [] };
        this.activeChatFriend = null;
        this.voiceManager = null;
        this.serverVersion = 0;
        this.turnTimerInterval = null;
        this.turnCountdownEndMs = 0;
        this.rewardsState = null;
        this.wheelRotation = 0;
        this.isSpinning = false;
        this.globalChatMessages = [];
        this.deferredInstallPrompt = null;
        const urlParams = new URLSearchParams(window.location.search);
        const rawRoom = (urlParams.get('room') || '').trim().toUpperCase();
        this.pendingJoinRoomCode = /^[A-Z0-9]{4,8}$/.test(rawRoom) ? rawRoom : null;

        this.init();
    }

    init() {
        this.updateProfileUI();
        this.loadAuthConfig();
        this.initPwaSupport();
        this.voiceManager = new VoiceManager(
            (targetId, signal) => this.sendSocket({ type: 'VOICE_SIGNAL', targetId, signal }),
            (speaking) => this.sendSocket({ type: 'VOICE_SPEAKING', speaking }),
            () => this.updateVoiceUI()
        );
        this.initWebSocket();
        this.boardRenderer = new LudoBoardRenderer('ludo-board-wrapper', this.onTokenSelected.bind(this));
        window.onLudoTokenClick = this.onTokenSelected.bind(this);
        const diceBox = document.getElementById('dice-box');
        if (diceBox) diceBox.innerHTML = this.renderDicePips(6);
    }

    /* ------------------- WEBSOCKET HANDLING ------------------- */
    initWebSocket() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${protocol}//${window.location.host}/ws`;

        this.socket = new WebSocket(wsUrl);

        this.socket.onopen = () => {
            console.log('Connected to Desi Ludo Server');
            if (this.user.isLoggedIn && (this.user.sessionToken || this.user.accountId)) {
                this.sendSocket({
                    type: 'SET_PROFILE',
                    accountId: this.user.accountId,
                    sessionToken: this.user.sessionToken,
                    name: this.user.name,
                    state: this.user.state
                });
            }
        };

        this.socket.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);
                this.handleSocketMessage(data);
            } catch (err) {
                console.error('Socket message parse error:', err);
            }
        };

        this.socket.onclose = () => {
            console.warn('Disconnected from server. Reconnecting in 2s...');
            setTimeout(() => this.initWebSocket(), 2000);
        };
    }

    sendSocket(data) {
        if (this.socket && this.socket.readyState === WebSocket.OPEN) {
            this.socket.send(JSON.stringify(data));
            return true;
        }
        console.warn('Socket not ready for:', data.type);
        return false;
    }

    handleSocketMessage(data) {
        switch (data.type) {
            case 'CONNECTED':
                this.user.id = data.playerId;
                this.serverVersion = data.serverVersion || 1;
                if (data.onlineStats) {
                    this.updateOnlineStatsUI(data.onlineStats);
                }
                if (Array.isArray(data.globalChat)) {
                    this.globalChatMessages = data.globalChat;
                    this.renderGlobalChat();
                }
                if (this.pendingJoinRoomCode && !this.user.isLoggedIn) {
                    this.showGlobalToast(`🔐 Sign in to join Private Room ${this.pendingJoinRoomCode}!`);
                    this.openAuthModal(false);
                }
                break;

            case 'ONLINE_STATS':
                this.updateOnlineStatsUI(data);
                break;

            case 'GLOBAL_CHAT_HISTORY':
                this.globalChatMessages = data.messages || [];
                this.renderGlobalChat();
                break;

            case 'GLOBAL_CHAT_MESSAGE':
                if (data.message) {
                    this.globalChatMessages.push(data.message);
                    if (this.globalChatMessages.length > 50) {
                        this.globalChatMessages = this.globalChatMessages.slice(-50);
                    }
                    this.renderGlobalChat();
                }
                break;

            case 'PROFILE_SYNC':
                this.applyProfileSync(data.profile);
                this.tryPendingRoomJoin();
                break;

            case 'LEADERBOARD_DATA':
                this.renderLeaderboard(data);
                break;

            case 'LOBBY_UPDATE':
                this.handleLobbyUpdate(data.lobby);
                break;

            case 'GAME_STARTED':
                this.handleGameStarted(data.gameState);
                break;

            case 'GAME_RECONNECTED':
                this.handleGameReconnected(data.gameState);
                break;

            case 'KICKED_FROM_GAME':
                this.handleKickedFromGame(data.reason);
                break;

            case 'GAME_UPDATE':
                this.updateQueue = this.updateQueue
                    .then(() => this.handleGameUpdate(data.gameState, data.rollResult, data.moveResult, data.timeoutNotice))
                    .catch(err => console.error('Game update queue error:', err));
                break;

            case 'REWARDS_STATUS':
                this.rewardsState = data.rewards || null;
                this.updateRewardsBadge();
                this.renderRewardsHub();
                break;

            case 'DAILY_BONUS_CLAIMED':
                if (data.profile) this.applyProfileSync(data.profile);
                this.showGlobalToast(data.message || `Claimed +${data.reward || 0} coins!`);
                window.soundEngine?.playVictory?.();
                this.sendSocket({ type: 'GET_REWARDS_STATUS' });
                break;

            case 'SPIN_RESULT':
                this.handleSpinResult(data);
                break;

            case 'CHAT_MESSAGE':
                this.displayChatMessage(data);
                break;

            case 'VOICE_AUTHORIZED':
                if (data.profile) this.applyProfileSync(data.profile);
                this.voiceManager.joinRoom(data.peers || []);
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`🎙️ ${data.message || 'Voice Connected!'}`);
                break;

            case 'VOICE_ACCESS_DENIED':
                if (data.profile) this.applyProfileSync(data.profile);
                this.handleVoiceDenied(data);
                break;

            case 'VOICE_PEER_JOINED':
                if (this.voiceManager) this.voiceManager.handlePeerJoined(data.peerId);
                break;

            case 'VOICE_PEER_LEFT':
                if (this.voiceManager) this.voiceManager.handlePeerLeft(data.peerId);
                delete this.speakingPlayers[data.peerId];
                break;

            case 'VOICE_SIGNAL':
                if (this.voiceManager) this.voiceManager.handleSignal(data.fromId, data.signal);
                break;

            case 'VOICE_STATUS':
                this.displayVoiceStatus(data);
                break;

            case 'FRIENDS_STATE':
                this.handleFriendsState(data);
                break;

            case 'USER_SEARCH_RESULTS':
                this.renderSearchResults(data.users || []);
                break;

            case 'FRIEND_MESSAGES':
                this.renderFriendMessages(data.friendId, data.messages || []);
                break;

            case 'FRIEND_MESSAGE_RECEIVED':
                this.handleIncomingFriendMessage(data.friendId, data.message);
                break;

            case 'FRIEND_REQUEST_RECEIVED':
                this.showFriendRequestPopup(data);
                break;

            case 'GAME_INVITE_RECEIVED':
                this.showGameInvitePopup(data);
                break;

            case 'ACTION_NOTICE':
                if (this.currentView === 'view-game' && this.boardRenderer) {
                    this.boardRenderer.showBoardToast(data.message);
                } else {
                    this.showGlobalToast(data.message);
                }
                break;

            case 'TOAST_ERROR':
                if (this.isSpinning) {
                    this.isSpinning = false;
                    this.renderRewardsHub();
                }
                alert(data.message);
                break;

            case 'SESSION_EXPIRED':
                this.clearAuthSession(false);
                this.showGlobalToast(data.message || 'Session expired. Please sign in again.');
                this.openAuthModal(false);
                break;
        }
    }

    /* ------------------- NAVIGATION & VIEWS ------------------- */
    switchView(viewId) {
        ['view-home', 'view-lobby', 'view-game'].forEach(id => {
            const el = document.getElementById(id);
            if (el) {
                if (id === viewId) {
                    el.classList.remove('hidden');
                    el.classList.add('flex');
                } else {
                    el.classList.add('hidden');
                    el.classList.remove('flex');
                }
            }
        });
        this.currentView = viewId;
        window.scrollTo(0, 0);
    }

    showHome() {
        this.stopTurnCountdown();
        if (this.lobbyCountdownInterval) {
            clearInterval(this.lobbyCountdownInterval);
            this.lobbyCountdownInterval = null;
        }
        this.currentLobby = null;
        if (this.voiceManager && this.voiceManager.inVoiceRoom) {
            this.sendSocket({ type: 'VOICE_LEAVE' });
            this.voiceManager.leaveRoom();
        }
        if (this.currentGameState) {
            this.sendSocket({ type: 'LEAVE_GAME' });
            this.currentGameState = null;
        }
        this.closeModal('modal-game-over');
        this.switchView('view-home');
    }

    openModal(modalId) {
        const modal = document.getElementById(modalId);
        if (modal) modal.classList.remove('hidden');
        window.soundEngine.playClick();
    }

    closeModal(modalId) {
        const modal = document.getElementById(modalId);
        if (modal) modal.classList.add('hidden');
        window.soundEngine.playClick();
    }

    applyProfileSync(profile) {
        if (!profile) return;
        this.user.coins = profile.coins;
        this.user.freeVoiceChats = profile.freeVoiceLeft;
        this.user.freeTextChats = profile.freeTextLeft;
        this.user.dailyTextsLeft = profile.dailyTextsLeft ?? 20;
        this.user.dailyVoicesLeft = profile.dailyVoicesLeft ?? 5;
        if (profile.rewards) {
            this.rewardsState = profile.rewards;
        }
        if (profile.stats) {
            this.user.stats = profile.stats;
        }
        if (profile.rankTier) {
            this.user.rankTier = profile.rankTier;
        }
        this.updateProfileUI();
        this.updateVoiceUI();
        this.updateFriendQuotaUI();
        this.updateRewardsBadge(profile.canClaimDaily, profile.canSpin);
        this.renderRewardsHub();
    }

    updateProfileUI() {
        document.getElementById('user-coins-display').innerText = this.user.coins.toLocaleString();
        document.getElementById('user-name-display').innerText = this.user.name;
        document.getElementById('user-state-badge').innerText = this.user.state;

        const textQuotaEl = document.getElementById('ingame-text-quota');
        if (textQuotaEl) {
            textQuotaEl.innerText = this.user.freeTextChats > 0
                ? `${this.user.freeTextChats} Free Texts`
                : '10 🪙 / custom text';
        }

        localStorage.setItem('desi_coins', this.user.coins.toString());
        localStorage.setItem('desi_user_name', this.user.name);
        localStorage.setItem('desi_logged_in', this.user.isLoggedIn.toString());
        if (this.user.accountId) localStorage.setItem('desi_account_id', this.user.accountId);
        if (this.user.sessionToken) localStorage.setItem('desi_session_token', this.user.sessionToken);
        if (this.user.email) localStorage.setItem('desi_email', this.user.email);
        localStorage.setItem('desi_state', this.user.state);
        localStorage.setItem('desi_voice_quota', this.user.freeVoiceChats.toString());
        localStorage.setItem('desi_text_quota', this.user.freeTextChats.toString());
    }

    toggleSound() {
        const muted = window.soundEngine.toggleMute();
        const btn = document.getElementById('sound-btn');
        btn.innerText = muted ? '🔇' : '🔊';
    }

    handleProfileClick() {
        if (!this.user.isLoggedIn) {
            this.openAuthModal(false);
        } else {
            document.getElementById('profile-modal-name').innerText = this.user.name;
            document.getElementById('profile-modal-id').innerText = this.user.email
                ? `Email: ${this.user.email}`
                : `Account ID: ${this.user.accountId || 'Local'}`;
            document.getElementById('profile-modal-state').innerText = this.user.state;
            document.getElementById('profile-modal-coins').innerText = `${this.user.coins.toLocaleString()} 🪙`;
            document.getElementById('profile-modal-voice').innerText = `${this.user.freeVoiceChats}`;
            document.getElementById('profile-modal-text').innerText = `${this.user.freeTextChats}`;

            const tier = this.user.rankTier || { icon: '🥉', label: 'Bronze' };
            const tierEl = document.getElementById('profile-modal-tier');
            if (tierEl) tierEl.innerText = `${tier.icon} ${tier.label}`;

            const stats = this.user.stats || { matches: 0, wins: 0, winRate: 0, captures: 0, bestStreak: 0 };
            const matchesEl = document.getElementById('profile-stat-matches');
            const winsEl = document.getElementById('profile-stat-wins');
            const capturesEl = document.getElementById('profile-stat-captures');
            const streakEl = document.getElementById('profile-stat-streak');
            if (matchesEl) matchesEl.innerText = `${stats.matches || 0}`;
            if (winsEl) winsEl.innerText = `${stats.wins || 0} (${stats.winRate || 0}%)`;
            if (capturesEl) capturesEl.innerText = `${stats.captures || 0}`;
            if (streakEl) streakEl.innerText = `${stats.bestStreak || 0}`;

            this.openModal('modal-profile');
        }
    }

    clearAuthSession(notifySocket = true) {
        this.user.isLoggedIn = false;
        this.user.accountId = null;
        this.user.sessionToken = null;
        this.user.email = '';
        this.user.name = 'Guest Player';
        localStorage.removeItem('desi_account_id');
        localStorage.removeItem('desi_session_token');
        localStorage.removeItem('desi_email');
        localStorage.setItem('desi_logged_in', 'false');
        if (notifySocket) {
            this.sendSocket({ type: 'LOGOUT_ACCOUNT' });
        }
        this.updateProfileUI();
    }

    logoutAccount() {
        this.clearAuthSession(true);
        try {
            if (window.google?.accounts?.id) {
                window.google.accounts.id.disableAutoSelect();
            }
        } catch (e) {}
        this.closeModal('modal-profile');
        this.showHome();
    }

    /* ------------------- GUEST MODE (VS AI BOT) ------------------- */
    openGuestModeDialog() {
        this.openModal('modal-guest-setup');
    }

    startGuestGame(playerCount) {
        this.closeModal('modal-guest-setup');
        window.soundEngine.playClick();

        this.sendSocket({
            type: 'START_GUEST_GAME',
            playerCount: playerCount,
            pool: 100
        });
    }

    /* ------------------- MULTIPLAYER & AUTH ------------------- */
    handleMultiplayerClick() {
        window.soundEngine.playClick();
        if (!this.user.isLoggedIn) {
            this.openAuthModal(true);
        } else {
            this.openModal('modal-state-select');
        }
    }

    openAuthModal(openArenaAfter = false) {
        this.openArenaAfterAuth = openArenaAfter;
        this.setAuthStatus('', '');
        this.resetEmailOtpStep();
        this.openModal('modal-auth');
        if (this.authConfig.googleEnabled) {
            this.initGoogleSignIn();
        }
    }

    setAuthStatus(message, kind = 'info') {
        const el = document.getElementById('auth-status-msg');
        if (!el) return;
        if (!message) {
            el.className = 'hidden text-xs font-bold rounded-xl px-3 py-2 mb-3 text-left';
            el.innerText = '';
            return;
        }
        const styles = {
            error: 'bg-rose-500/20 border border-rose-500/50 text-rose-200',
            success: 'bg-emerald-500/20 border border-emerald-500/50 text-emerald-200',
            info: 'bg-amber-500/20 border border-amber-500/40 text-amber-200'
        };
        el.className = `text-xs font-bold rounded-xl px-3 py-2 mb-3 text-left ${styles[kind] || styles.info}`;
        el.innerText = message;
    }

    async loadAuthConfig() {
        try {
            const resp = await fetch('/api/auth/config');
            if (!resp.ok) return;
            this.authConfig = await resp.json();
            if (this.authConfig.googleEnabled && this.authConfig.googleClientId) {
                this.initGoogleSignIn();
            }
        } catch (e) {
            console.warn('Could not load auth config:', e);
        }
    }

    initGoogleSignIn() {
        if (!this.authConfig.googleEnabled || !this.authConfig.googleClientId) return;
        const container = document.getElementById('google-signin-btn-container');
        const fallbackBtn = document.getElementById('google-fallback-btn');

        const renderGoogleButton = () => {
            if (!window.google?.accounts?.id || !container) return;
            window.google.accounts.id.initialize({
                client_id: this.authConfig.googleClientId,
                callback: (res) => this.handleGoogleCredentialResponse(res)
            });
            container.innerHTML = '';
            window.google.accounts.id.renderButton(container, {
                theme: 'filled_blue',
                size: 'large',
                shape: 'pill',
                width: 280,
                text: 'continue_with'
            });
            if (fallbackBtn) fallbackBtn.classList.add('hidden');
        };

        if (window.google?.accounts?.id) {
            renderGoogleButton();
            return;
        }

        if (!document.getElementById('gsi-client-script')) {
            const script = document.createElement('script');
            script.id = 'gsi-client-script';
            script.src = 'https://accounts.google.com/gsi/client';
            script.async = true;
            script.defer = true;
            script.onload = renderGoogleButton;
            document.head.appendChild(script);
        }
    }

    loginWithGoogle() {
        if (this.authConfig.googleEnabled && window.google?.accounts?.id) {
            window.google.accounts.id.prompt();
            return;
        }
        this.setAuthStatus(
            'Google Sign-In needs GOOGLE_CLIENT_ID configured in .env on the server. Use Email OTP below!',
            'info'
        );
    }

    async handleGoogleCredentialResponse(response) {
        if (!response?.credential) return;
        this.setAuthStatus('Verifying Google account...', 'info');
        try {
            const resp = await fetch('/api/auth/google', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ idToken: response.credential, state: this.user.state })
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                this.setAuthStatus(data.error || 'Google Sign-In failed.', 'error');
                return;
            }
            this.completeAuthenticatedLogin(data.profile, data.sessionToken, data.message);
        } catch (err) {
            this.setAuthStatus('Network error during Google Sign-In.', 'error');
        }
    }

    resetEmailOtpStep() {
        this.pendingOtpEmail = '';
        const emailStep = document.getElementById('auth-email-step');
        const otpStep = document.getElementById('auth-otp-step');
        const otpInput = document.getElementById('auth-otp-input');
        if (emailStep) emailStep.classList.remove('hidden');
        if (otpStep) otpStep.classList.add('hidden');
        if (otpInput) otpInput.value = '';
    }

    async requestEmailOtp(isResend = false) {
        const emailInput = document.getElementById('auth-email-input');
        const email = (isResend ? this.pendingOtpEmail : emailInput?.value || '').trim().toLowerCase();
        if (!email || !email.includes('@')) {
            this.setAuthStatus('Please enter a valid email address.', 'error');
            return;
        }

        const sendBtn = document.getElementById('send-otp-btn');
        if (sendBtn) sendBtn.disabled = true;
        this.setAuthStatus('Sending 6-digit OTP...', 'info');

        try {
            const resp = await fetch('/api/auth/email/request-otp', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email })
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                this.setAuthStatus(data.error || 'Failed to send OTP.', 'error');
                return;
            }
            this.pendingOtpEmail = email;
            document.getElementById('auth-email-step')?.classList.add('hidden');
            document.getElementById('auth-otp-step')?.classList.remove('hidden');
            const targetEl = document.getElementById('auth-otp-target-email');
            if (targetEl) targetEl.innerText = email;
            document.getElementById('auth-otp-input')?.focus();
            this.setAuthStatus(data.message || `OTP sent to ${email}`, 'success');
        } catch (err) {
            this.setAuthStatus('Could not reach server to send OTP.', 'error');
        } finally {
            if (sendBtn) sendBtn.disabled = false;
        }
    }

    async verifyEmailOtp() {
        const email = this.pendingOtpEmail || (document.getElementById('auth-email-input')?.value || '').trim().toLowerCase();
        const otp = (document.getElementById('auth-otp-input')?.value || '').trim();
        const name = (document.getElementById('auth-name-input')?.value || '').trim();

        if (!email || otp.length !== 6) {
            this.setAuthStatus('Please enter the 6-digit OTP code.', 'error');
            return;
        }

        const verifyBtn = document.getElementById('verify-otp-btn');
        if (verifyBtn) verifyBtn.disabled = true;
        this.setAuthStatus('Verifying OTP...', 'info');

        try {
            const resp = await fetch('/api/auth/email/verify-otp', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email, otp, name, state: this.user.state })
            });
            const data = await resp.json();
            if (!resp.ok || !data.ok) {
                this.setAuthStatus(data.error || 'OTP verification failed.', 'error');
                return;
            }
            this.completeAuthenticatedLogin(data.profile, data.sessionToken, data.message);
        } catch (err) {
            this.setAuthStatus('Network error verifying OTP.', 'error');
        } finally {
            if (verifyBtn) verifyBtn.disabled = false;
        }
    }

    completeAuthenticatedLogin(profile, sessionToken, message) {
        if (!profile) return;
        this.user.accountId = profile.accountId;
        this.user.sessionToken = sessionToken;
        this.user.email = profile.email || '';
        this.user.name = profile.name;
        this.user.state = profile.state || this.user.state;
        this.user.isLoggedIn = true;
        this.applyProfileSync(profile);
        this.closeModal('modal-auth');

        this.sendSocket({
            type: 'SET_PROFILE',
            accountId: this.user.accountId,
            sessionToken: this.user.sessionToken,
            name: this.user.name,
            state: this.user.state
        });

        this.showGlobalToast(message || `Welcome back, ${this.user.name}! 🪙`);
        if (this.openArenaAfterAuth) {
            this.openArenaAfterAuth = false;
            this.openModal('modal-state-select');
        }
    }

    /* ------------------- STATE & POOL SELECTION ------------------- */
    setSelectedState(state, icon) {
        this.selectedState = state;
        this.user.state = state;
        this.updateProfileUI();
        window.soundEngine.playClick();

        document.querySelectorAll('.state-btn').forEach(btn => {
            btn.classList.remove('bg-emerald-600/30', 'border-emerald-500');
            btn.classList.add('bg-slate-700/60', 'border-transparent');
        });

        const activeBtn = event.currentTarget;
        activeBtn.classList.remove('bg-slate-700/60', 'border-transparent');
        activeBtn.classList.add('bg-emerald-600/30', 'border-emerald-500');
    }

    setSelectedPool(pool) {
        this.selectedPool = pool;
        window.soundEngine.playClick();

        document.querySelectorAll('.pool-btn').forEach(btn => {
            btn.classList.remove('bg-amber-500/20', 'border-amber-500');
            btn.classList.add('bg-slate-700/50', 'border-transparent');
        });

        const activeBtn = event.currentTarget;
        activeBtn.classList.remove('bg-slate-700/50', 'border-transparent');
        activeBtn.classList.add('bg-amber-500/20', 'border-amber-500');
    }

    joinSelectedLobby() {
        if (this.user.coins < this.selectedPool) {
            alert(`You need ${this.selectedPool} coins to join this pool. Watch an ad to get free coins!`);
            this.closeModal('modal-state-select');
            this.openRewardAdModal();
            return;
        }

        this.closeModal('modal-state-select');
        window.soundEngine.playClick();

        this.sendSocket({
            type: 'JOIN_STATE_LOBBY',
            state: this.selectedState,
            pool: this.selectedPool,
            maxPlayers: 4
        });
    }

    /* ------------------- LOBBY & READY SYSTEM ------------------- */
    handleLobbyUpdate(lobby) {
        this.currentLobby = lobby;
        const privModal = document.getElementById('modal-private-room');
        if (privModal && !privModal.classList.contains('hidden')) {
            privModal.classList.add('hidden');
        }
        this.switchView('view-lobby');

        document.getElementById('lobby-title').innerText = lobby.isPrivate ? 'Friends Private Room' : `${lobby.state} Room`;
        document.getElementById('lobby-pool-info').innerText = `Pool: ${lobby.pool} Coins • ${lobby.maxPlayers} Players`;

        const codeBanner = document.getElementById('lobby-private-code-banner');
        const codeText = document.getElementById('lobby-room-code-text');
        if (codeBanner && codeText) {
            if (lobby.isPrivate && lobby.roomCode) {
                codeText.innerText = lobby.roomCode;
                codeBanner.classList.remove('hidden');
            } else {
                codeBanner.classList.add('hidden');
            }
        }

        this.renderLobbySlots(lobby);

        // Start 5-Minute Timer Countdown
        this.startLobbyTimer(lobby.remainingSeconds);
    }

    renderLobbySlots(lobby) {
        if (!lobby) return;
        const slotsContainer = document.getElementById('lobby-player-slots');
        if (!slotsContainer) return;
        let slotsHtml = '';

        for (let i = 0; i < lobby.maxPlayers; i++) {
            const player = lobby.players[i];
            if (player) {
                const isMe = player.id === this.user.id;
                const friendHtml = (!isMe && this.user.isLoggedIn && player.accountId)
                    ? this.getFriendActionHtml(player.accountId)
                    : '';
                slotsHtml += `
                    <div class="bg-slate-900/80 border ${player.isReady ? 'border-emerald-500 bg-emerald-950/20' : 'border-slate-700'} rounded-2xl p-3 flex items-center justify-between shadow">
                        <div class="flex items-center gap-2.5 overflow-hidden">
                            <div class="w-10 h-10 rounded-full bg-gradient-to-tr from-amber-500 to-rose-500 flex items-center justify-center font-bold text-sm shadow shrink-0">
                                ${player.name.charAt(0)}
                            </div>
                            <div class="overflow-hidden">
                                <div class="font-bold text-xs text-white truncate max-w-[100px]">${player.name} ${isMe ? '(You)' : ''}</div>
                                <div class="text-[10px] text-emerald-400 font-semibold flex items-center gap-1">${player.state}${friendHtml}</div>
                            </div>
                        </div>
                        <div class="shrink-0">
                            ${player.isReady
                                ? '<span class="bg-emerald-500 text-slate-950 text-[10px] font-black px-2 py-0.5 rounded-full shadow">READY</span>'
                                : '<span class="bg-slate-700 text-slate-400 text-[10px] font-bold px-2 py-0.5 rounded-full animate-pulse">WAITING</span>'}
                        </div>
                    </div>
                `;
            } else {
                slotsHtml += `
                    <div class="bg-slate-900/40 border border-dashed border-slate-700 rounded-2xl p-3 flex items-center justify-center text-slate-500 text-xs font-semibold gap-2">
                        <span class="animate-spin text-base">⏳</span>
                        <span>Waiting player...</span>
                    </div>
                `;
            }
        }
        slotsContainer.innerHTML = slotsHtml;

        // Render Quick Invite Online Friends inside Lobby
        const inviteBox = document.getElementById('lobby-invite-friends');
        const inviteList = document.getElementById('lobby-invite-friends-list');
        if (inviteBox && inviteList) {
            const inLobbyIds = new Set(lobby.players.map(p => p.accountId));
            const onlineFriends = (this.friendsState.friends || []).filter(f => f.online && !inLobbyIds.has(f.accountId));
            if (onlineFriends.length > 0 && lobby.players.length < lobby.maxPlayers) {
                inviteBox.classList.remove('hidden');
                inviteList.innerHTML = onlineFriends.map(f => `
                    <button onclick="app.inviteFriendToGame('${f.accountId}')" class="bg-indigo-600/40 hover:bg-indigo-500 border border-indigo-400/40 text-white text-[11px] font-bold px-2.5 py-1 rounded-xl flex items-center gap-1.5 transition">
                        <span class="w-2 h-2 rounded-full bg-emerald-400"></span>
                        <span>+ Invite ${this._escapeHtml(f.name)}</span>
                    </button>
                `).join('');
            } else {
                inviteBox.classList.add('hidden');
            }
        }

        // Check if self is ready
        const me = lobby.players.find(p => p.id === this.user.id);
        this.isUserReady = me ? me.isReady : false;
        const readyBtn = document.getElementById('lobby-ready-btn');
        const readyText = document.getElementById('lobby-ready-text');

        if (this.isUserReady) {
            readyBtn.className = "flex-1 py-3.5 px-4 rounded-2xl bg-amber-600 hover:bg-amber-500 font-bold text-white shadow-lg transition transform active:scale-95 flex items-center justify-center gap-2";
            readyText.innerText = "CANCEL READY";
        } else {
            readyBtn.className = "flex-1 py-3.5 px-4 rounded-2xl bg-gradient-to-r from-emerald-600 to-teal-500 hover:from-emerald-500 hover:to-teal-400 font-bold text-white shadow-lg shadow-emerald-600/30 transition transform active:scale-95 flex items-center justify-center gap-2";
            readyText.innerText = "I AM READY";
        }
    }

    startLobbyTimer(seconds) {
        if (this.lobbyCountdownInterval) {
            clearInterval(this.lobbyCountdownInterval);
        }

        let remaining = seconds;
        const timerEl = document.getElementById('lobby-countdown');

        const updateDisplay = () => {
            const mins = Math.floor(remaining / 60);
            const secs = remaining % 60;
            timerEl.innerText = `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
            if (remaining <= 0) {
                clearInterval(this.lobbyCountdownInterval);
                this.startLobbyNow(); // Auto start with bots if timer expires
            }
            remaining--;
        };

        updateDisplay();
        this.lobbyCountdownInterval = setInterval(updateDisplay, 1000);
    }

    toggleReady() {
        window.soundEngine.playClick();
        this.sendSocket({
            type: 'TOGGLE_READY',
            ready: !this.isUserReady
        });
    }

    startLobbyNow() {
        window.soundEngine.playClick();
        this.sendSocket({
            type: 'START_LOBBY_NOW'
        });
    }

    leaveLobby() {
        window.soundEngine.playClick();
        this.currentLobby = null;
        this.sendSocket({
            type: 'LEAVE_LOBBY'
        });
        this.showHome();
    }

    /* ------------------- IN-GAME PLAY & RULES ------------------- */
    handleGameStarted(gameState) {
        if (this.lobbyCountdownInterval) {
            clearInterval(this.lobbyCountdownInterval);
            this.lobbyCountdownInterval = null;
        }
        this.currentLobby = null;

        // Only deduct locally if not backed by server account (guest practice has no server wallet sync)
        if (!this.user.accountId && this.user.isLoggedIn && gameState.poolAmount > 0) {
            this.user.coins = Math.max(0, this.user.coins - Math.floor(gameState.poolAmount / gameState.players.length));
            this.updateProfileUI();
        }

        this.speakingPlayers = {};
        this.updateQueue = Promise.resolve();
        this.isAutoMoving = false;
        this.currentGameState = gameState;

        const chatFeed = document.getElementById('ingame-chat-history');
        if (chatFeed) {
            chatFeed.innerHTML = '<div class="text-[11px] text-slate-500 text-center my-auto">Match started! Send a message to chat with players.</div>';
        }

        this.closeModal('modal-friends');
        this.closeModal('modal-private-room');
        this.closeModal('modal-rewards-hub');
        this.closeModal('modal-game-over');
        this.switchView('view-game');
        this.updateVoiceUI();
        this.renderGame(gameState);
        this.startTurnCountdown(gameState);
        window.soundEngine.playVictory();
    }

    handleGameReconnected(gameState) {
        if (!gameState) return;
        this.stopTurnCountdown();
        if (this.lobbyCountdownInterval) {
            clearInterval(this.lobbyCountdownInterval);
            this.lobbyCountdownInterval = null;
        }
        this.currentLobby = null;
        this.speakingPlayers = {};
        this.updateQueue = Promise.resolve();
        this.isAutoMoving = false;
        this.currentGameState = gameState;

        this.closeModal('modal-friends');
        this.closeModal('modal-private-room');
        this.closeModal('modal-rewards-hub');
        this.closeModal('modal-game-over');
        this.switchView('view-game');
        this.updateVoiceUI();
        this.renderGame(gameState);
        this.startTurnCountdown(gameState);
        this.showGlobalToast('🔄 Reconnected back to your live match!');
    }

    handleKickedFromGame(reason) {
        this.stopTurnCountdown();
        if (this.voiceManager && this.voiceManager.inVoiceRoom) {
            this.sendSocket({ type: 'VOICE_LEAVE' });
            this.voiceManager.leaveRoom();
        }
        this.currentGameState = null;
        this.closeModal('modal-game-over');
        this.switchView('view-home');
        this.showGlobalToast(reason || 'Removed from match after 3 missed turns.');
    }

    async handleGameUpdate(gameState, rollResult, moveResult, timeoutNotice = null) {
        this.currentGameState = gameState;
        this.isAutoMoving = Boolean(rollResult && rollResult.autoMove);

        if (rollResult) {
            window.soundEngine.playDiceRoll();
            this.animateDice(rollResult.dice);
            await new Promise(r => setTimeout(r, 320));
            if (rollResult.forfeited) {
                this.boardRenderer.showBoardToast('⚠️ 3 Sixes! Turn Forfeited');
            }
        }

        if (moveResult && moveResult.fromStep !== undefined && moveResult.toStep !== undefined) {
            this.isAutoMoving = false;
            // Animate step-by-step hopping across cells!
            await this.boardRenderer.animateStepByStepMove(
                moveResult.playerId,
                moveResult.color,
                moveResult.tokenId,
                moveResult.fromStep,
                moveResult.toStep
            );

            if (moveResult.captured && moveResult.captured.length > 0) {
                window.soundEngine.playCapture();
                const names = moveResult.captured.map(c => c.player).join(', ');
                this.boardRenderer.showBoardToast(`⚔️ Captured ${names}!`);
            } else if (moveResult.toStep === 56) {
                const mover = gameState.players.find(p => p.id === moveResult.playerId);
                if (mover && mover.hasWon && mover.rank > 0) {
                    const crown = mover.rank === 1 ? '👑' : (mover.rank === 2 ? '🥈' : '🥉');
                    this.boardRenderer.showBoardToast(`${crown} ${mover.name} finished #${mover.rank}!`);
                    window.soundEngine.playVictory();
                }
            }
        }

        this.renderGame(gameState, this.isAutoMoving);
        this.startTurnCountdown(gameState);

        if (timeoutNotice) {
            if (timeoutNotice.kicked) {
                this.showGlobalToast(`⛔ ${timeoutNotice.playerName} removed (3 missed turns)!`);
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`⛔ ${timeoutNotice.playerName} removed (3 missed turns)`);
            } else if (timeoutNotice.timeoutAutoPlay) {
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`⏱️ ${timeoutNotice.playerName} timed out — auto-played (${timeoutNotice.missedTurns}/3)`);
            } else if (timeoutNotice.eliminated) {
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`🚪 ${timeoutNotice.playerName} exited the match`);
            } else if (timeoutNotice.disconnected) {
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`📡 ${timeoutNotice.playerName} disconnected (seat held)`);
            } else if (timeoutNotice.reconnected) {
                if (this.boardRenderer) this.boardRenderer.showBoardToast(`✅ ${timeoutNotice.playerName} reconnected!`);
            }
        }

        // Check Game Over
        if (gameState.gameOver) {
            this.stopTurnCountdown();
            this.handleGameOver(gameState);
        }
    }

    renderGame(gameState, autoMoving = false) {
        // Room Title & Pool
        document.getElementById('game-room-name').innerText = `${gameState.players[0].state || 'All India'} Arena`;
        document.getElementById('game-pool-tag').innerText = `🪙 ${gameState.poolAmount} Pool`;

        // Players Bar
        const playersBar = document.getElementById('game-players-bar');
        let playersHtml = '';

        const colorClasses = {
            red: { bg: 'border-rose-500 bg-rose-950/20 text-rose-300', dot: 'bg-rose-500' },
            green: { bg: 'border-emerald-500 bg-emerald-950/20 text-emerald-300', dot: 'bg-emerald-500' },
            yellow: { bg: 'border-amber-500 bg-amber-950/20 text-amber-300', dot: 'bg-amber-500' },
            blue: { bg: 'border-blue-500 bg-blue-950/20 text-blue-300', dot: 'bg-blue-500' }
        };

        const rankBadges = {
            1: '<span class="bg-amber-500/20 text-amber-300 border border-amber-400/50 px-1.5 py-0.5 rounded-full text-[10px] font-black">👑 1st</span>',
            2: '<span class="bg-slate-400/20 text-slate-200 border border-slate-400/50 px-1.5 py-0.5 rounded-full text-[10px] font-black">🥈 2nd</span>',
            3: '<span class="bg-orange-500/20 text-orange-300 border border-orange-400/50 px-1.5 py-0.5 rounded-full text-[10px] font-black">🥉 3rd</span>',
            4: '<span class="bg-slate-700 text-slate-400 px-1.5 py-0.5 rounded-full text-[10px] font-bold">4th</span>'
        };

        gameState.players.forEach((p, idx) => {
            const isTurn = gameState.currentPlayerIndex === idx;
            const style = colorClasses[p.color] || colorClasses.red;
            const rankHtml = p.rank > 0 ? rankBadges[p.rank] || '' : '';
            const isSpeaking = Boolean(this.speakingPlayers[p.id]);
            const friendBtn = (!p.isBot && p.id !== this.user.id && this.user.isLoggedIn && p.accountId)
                ? this.getFriendActionHtml(p.accountId)
                : '';
            const statusBadges = [];
            if (p.isEliminated) {
                statusBadges.push('<span class="text-rose-400 font-bold">🚪 Exited</span>');
            } else if (p.isDisconnected) {
                statusBadges.push('<span class="text-amber-300 font-bold">📡 Offline</span>');
            } else if (!p.isBot) {
                const left = Math.max(0, 3 - Number(p.missedTurns || 0));
                const colorTxt = left === 1 ? 'text-rose-400' : (left === 2 ? 'text-amber-300' : 'text-emerald-300');
                statusBadges.push(
                    `<span class="inline-flex items-center gap-1 ${colorTxt} font-bold" title="Chances left before removal">${this.renderChanceDotsHtml(left, 3, true)}<span>${left}/3</span></span>`
                );
            }
            const statusHtml = statusBadges.length ? statusBadges.join(' ') : p.state;

            playersHtml += `
                <div class="border ${style.bg} ${isTurn ? 'ring-2 ring-white scale-102 shadow-lg' : 'opacity-75'} ${p.isEliminated ? 'opacity-40 grayscale' : ''} rounded-xl p-2 flex items-center justify-between transition-all">
                    <div class="flex items-center gap-2 overflow-hidden">
                        <span class="w-3 h-3 rounded-full ${style.dot} shadow shrink-0"></span>
                        <div class="truncate">
                            <div class="font-bold text-xs truncate flex items-center gap-1">
                                <span>${p.name}</span>
                                ${isSpeaking ? '<span class="text-emerald-400 animate-pulse text-xs" title="Speaking">🎙️</span>' : ''}
                            </div>
                            <div class="text-[9px] text-slate-400 flex items-center gap-1">${statusHtml} ${friendBtn}</div>
                        </div>
                    </div>
                    <div class="flex items-center gap-1.5 font-bold text-[10px] shrink-0">
                        ${rankHtml}
                        <span>🏠 ${p.finishedCount}/4</span>
                    </div>
                </div>
            `;
        });
        playersBar.innerHTML = playersHtml;

        // Current Turn Indicator
        const curr = gameState.currentPlayer;
        const isMyTurn = curr.id === this.user.id;
        const turnTextEl = document.getElementById('current-turn-player');
        turnTextEl.innerText = `${curr.name} (${curr.color.toUpperCase()})`;

        // Action Roll Button State
        const rollBtn = document.getElementById('roll-action-btn');
        if (isMyTurn && !gameState.hasRolled && !gameState.gameOver) {
            rollBtn.disabled = false;
            rollBtn.classList.remove('opacity-50', 'pointer-events-none');
            rollBtn.classList.add('glow-pulse');
        } else {
            rollBtn.disabled = true;
            rollBtn.classList.add('opacity-50', 'pointer-events-none');
            rollBtn.classList.remove('glow-pulse');
        }

        // Ticker Logs
        const ticker = document.getElementById('action-ticker');
        if (gameState.logs && gameState.logs.length > 0) {
            ticker.innerText = gameState.logs[gameState.logs.length - 1];
        }

        // Render Tokens on Board
        this.boardRenderer.updateTokens(gameState, this.user.id, autoMoving);
    }

    renderDicePips(val) {
        // High visibility, large 3D dice dots layout
        const pipConfigs = {
            1: [4],
            2: [0, 8],
            3: [0, 4, 8],
            4: [0, 2, 6, 8],
            5: [0, 2, 4, 6, 8],
            6: [0, 3, 6, 2, 5, 8]
        };

        const active = pipConfigs[val] || [4];
        let html = '<div class="w-full h-full grid grid-cols-3 grid-rows-3 p-2 sm:p-2.5 gap-1.5 items-center justify-items-center bg-white">';
        for (let i = 0; i < 9; i++) {
            if (active.includes(i)) {
                html += '<div class="w-4 h-4 sm:w-5 sm:h-5 rounded-full bg-slate-950 shadow-md transform scale-105"></div>';
            } else {
                html += '<div class="w-4 h-4 sm:w-5 sm:h-5"></div>';
            }
        }
        html += '</div>';
        return html;
    }

    animateDice(val) {
        const diceBox = document.getElementById('dice-box');
        const numBadge = document.getElementById('dice-result-num');

        if (this.diceAnimInterval) {
            clearInterval(this.diceAnimInterval);
            this.diceAnimInterval = null;
        }

        diceBox.classList.add('shake-anim');

        // Rapid rolling animation through numbers
        let rolls = 0;
        this.diceAnimInterval = setInterval(() => {
            const randomVal = Math.floor(Math.random() * 6) + 1;
            diceBox.innerHTML = this.renderDicePips(randomVal);
            rolls++;
            if (rolls >= 5) {
                clearInterval(this.diceAnimInterval);
                this.diceAnimInterval = null;
                diceBox.classList.remove('shake-anim');
                diceBox.innerHTML = this.renderDicePips(val);
                if (numBadge) {
                    numBadge.innerText = val.toString();
                    numBadge.className = val === 6 
                        ? 'text-base font-black text-emerald-400 animate-bounce' 
                        : 'text-sm font-black text-amber-300';
                }
            }
        }, 60);
    }

    rollDice() {
        if (!this.currentGameState) return;
        const isMyTurn = this.currentGameState.currentPlayer.id === this.user.id;
        if (!isMyTurn || this.currentGameState.hasRolled) return;

        window.soundEngine.playClick();
        this.sendSocket({
            type: 'ROLL_DICE'
        });
    }

    onTokenSelected(playerId, tokenId) {
        if (!this.currentGameState || this.isAutoMoving) return;
        if (playerId !== this.user.id) return;

        this.sendSocket({
            type: 'MOVE_TOKEN',
            tokenId: tokenId
        });
    }

    /* ------------------- VOICE & IN-GAME CHAT ------------------- */
    toggleVoiceChat() {
        if (this.voiceManager && this.voiceManager.inVoiceRoom) {
            this.sendSocket({ type: 'VOICE_LEAVE' });
            this.voiceManager.leaveRoom();
            this.updateVoiceUI();
            return;
        }
        this.sendSocket({
            type: 'VOICE_JOIN_REQUEST',
            unlockWithCoins: false
        });
    }

    handleVoiceDenied(data) {
        if (data.requiresLogin) {
            alert(data.reason || 'Please sign in to use multiplayer Voice Chat.');
            this.openModal('modal-auth');
            return;
        }
        if (data.reason === 'NEEDS_COIN_UNLOCK') {
            const buy = confirm('Free voice quota finished!\nUnlock 3 more voice sessions for 50 coins?');
            if (buy) {
                this.sendSocket({
                    type: 'VOICE_JOIN_REQUEST',
                    unlockWithCoins: true
                });
            }
            return;
        }
        if (data.reason && data.reason.includes('Not enough coins')) {
            const watch = confirm(`${data.reason}\n\nWatch a quick ad for +200 free coins?`);
            if (watch) this.openRewardAdModal();
            return;
        }
        alert(data.reason || 'Voice chat unavailable.');
    }

    toggleVoiceMute() {
        if (!this.voiceManager || !this.voiceManager.inVoiceRoom) return;
        this.voiceManager.toggleMute();
        this.updateVoiceUI();
    }

    updateVoiceUI() {
        const btn = document.getElementById('game-voice-btn');
        const btnText = document.getElementById('voice-status-text');
        const micBtn = document.getElementById('game-mic-btn');
        const micText = document.getElementById('mic-btn-text');
        if (!btn || !btnText || !micBtn) return;

        if (this.voiceManager && this.voiceManager.inVoiceRoom) {
            btn.className = 'flex items-center gap-1.5 bg-emerald-600/30 border border-emerald-400 px-3 py-1 rounded-full text-emerald-200 font-bold transition';
            btnText.innerText = 'Voice ON';
            micBtn.classList.remove('hidden');
            micBtn.classList.add('flex');
            if (!this.voiceManager.micAvailable) {
                micBtn.className = 'flex items-center gap-1 bg-slate-600 px-2.5 py-1 rounded-full text-slate-200 font-bold text-[11px] transition';
                micText.innerText = 'Listen Only';
            } else if (this.voiceManager.isMuted) {
                micBtn.className = 'flex items-center gap-1 bg-rose-600 hover:bg-rose-500 px-2.5 py-1 rounded-full text-white font-bold text-[11px] transition';
                micText.innerText = 'Muted';
            } else {
                micBtn.className = 'flex items-center gap-1 bg-emerald-600 hover:bg-emerald-500 px-2.5 py-1 rounded-full text-white font-bold text-[11px] transition';
                micText.innerText = 'Mic ON';
            }
        } else {
            btn.className = 'flex items-center gap-1.5 bg-slate-700 hover:bg-slate-600 border border-slate-600 px-3 py-1 rounded-full text-slate-200 font-bold transition';
            btnText.innerText = this.user.freeVoiceChats > 0
                ? `Voice (${this.user.freeVoiceChats} Free)`
                : 'Voice (50 🪙)';
            micBtn.classList.add('hidden');
            micBtn.classList.remove('flex');
        }
    }

    toggleChatDrawer() {
        const drawer = document.getElementById('chat-drawer');
        drawer.classList.toggle('hidden');
        if (!drawer.classList.contains('hidden')) {
            const input = document.getElementById('ingame-chat-input');
            if (input) input.focus();
        }
    }

    sendCustomChat() {
        const input = document.getElementById('ingame-chat-input');
        if (!input) return;
        const msg = input.value.trim();
        if (!msg) return;
        this.sendSocket({
            type: 'SEND_CHAT',
            message: msg,
            preset: false
        });
        input.value = '';
    }

    sendPresetChat(msg) {
        this.sendSocket({
            type: 'SEND_CHAT',
            message: msg,
            preset: true
        });
        this.toggleChatDrawer();
    }

    displayChatMessage(data) {
        const ticker = document.getElementById('action-ticker');
        if (ticker) ticker.innerText = `💬 ${data.sender}: ${data.text}`;
        if (this.boardRenderer) {
            this.boardRenderer.showBoardToast(`💬 ${data.sender}: ${data.text}`);
        }

        const feed = document.getElementById('ingame-chat-history');
        if (feed) {
            if (feed.innerText.includes('Say hi to other players') || feed.innerText.includes('Match started!')) {
                feed.innerHTML = '';
            }
            const isMe = data.senderId === this.user.id;
            const colorDots = {
                red: 'bg-rose-500',
                green: 'bg-emerald-500',
                yellow: 'bg-amber-500',
                blue: 'bg-blue-500'
            };
            const dot = colorDots[data.color] || 'bg-slate-400';
            const timeStr = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
            const bubbleClass = isMe
                ? 'bg-indigo-600/35 border-indigo-400/40 self-end'
                : 'bg-slate-900/80 border-slate-700 self-start';

            feed.insertAdjacentHTML('beforeend', `
                <div class="max-w-[92%] border ${bubbleClass} rounded-2xl px-3 py-2 text-xs shadow">
                    <div class="flex items-center justify-between gap-2 mb-0.5">
                        <div class="flex items-center gap-1.5 font-bold text-[11px] text-amber-300">
                            <span class="w-2 h-2 rounded-full ${dot}"></span>
                            <span>${this._escapeHtml(data.sender)}${isMe ? ' (You)' : ''}</span>
                        </div>
                        <span class="text-[9px] text-slate-400">${timeStr}</span>
                    </div>
                    <div class="text-slate-100 break-words">${this._escapeHtml(data.text)}</div>
                </div>
            `);
            feed.scrollTop = feed.scrollHeight;
        }

        window.soundEngine.playTokenMove();
    }

    displayVoiceStatus(data) {
        if (data.senderId) {
            this.speakingPlayers[data.senderId] = Boolean(data.speaking);
            if (this.currentGameState) {
                this.renderGame(this.currentGameState, this.isAutoMoving);
            }
        }
        if (data.speaking) {
            const ticker = document.getElementById('action-ticker');
            if (ticker) ticker.innerText = `🎙️ ${data.sender} is speaking...`;
        }
    }

    /* ------------------- FRIENDS & DIRECT CHAT BOX ------------------- */
    getFriendRelation(accountId) {
        if (!accountId || !this.friendsState) return 'none';
        if ((this.friendsState.friends || []).some(f => f.accountId === accountId)) return 'friend';
        if ((this.friendsState.incomingRequests || []).some(r => r.accountId === accountId)) return 'incoming';
        if ((this.friendsState.outgoingRequests || []).includes(accountId)) return 'outgoing';
        return 'none';
    }

    isFriendOrRequested(accountId) {
        return this.getFriendRelation(accountId) !== 'none';
    }

    getFriendActionHtml(accountId) {
        const rel = this.getFriendRelation(accountId);
        if (rel === 'friend') {
            return '<span class="ml-1 text-[9px] bg-emerald-600/30 text-emerald-300 px-1.5 py-0.5 rounded font-bold">✓ Friend</span>';
        }
        if (rel === 'incoming') {
            return `<button onclick="event.stopPropagation(); app.respondFriendRequest('${accountId}', true)" class="ml-1 text-[9px] bg-emerald-600 hover:bg-emerald-500 text-white px-1.5 py-0.5 rounded font-bold animate-pulse">Accept ✓</button>`;
        }
        if (rel === 'outgoing') {
            return '<span class="ml-1 text-[9px] bg-amber-500/20 text-amber-300 px-1.5 py-0.5 rounded font-bold">⏳ Sent</span>';
        }
        return `<button onclick="event.stopPropagation(); app.sendFriendRequest('${accountId}')" class="ml-1 text-[9px] bg-indigo-600/50 hover:bg-indigo-500 text-indigo-100 px-1.5 py-0.5 rounded font-bold transition">+Friend</button>`;
    }

    showFriendRequestPopup(data) {
        window.soundEngine.playTokenMove();
        const existing = document.getElementById('friend-req-popup');
        if (existing) existing.remove();

        const popup = document.createElement('div');
        popup.id = 'friend-req-popup';
        popup.className = 'fixed bottom-5 right-5 z-[60] bg-slate-900 border-2 border-amber-400 rounded-2xl p-3.5 shadow-2xl max-w-xs w-full flex flex-col gap-2.5';
        popup.innerHTML = `
            <div class="flex items-start justify-between gap-2">
                <div>
                    <div class="text-xs font-black text-amber-300">👋 Friend Request!</div>
                    <div class="text-xs text-white font-semibold mt-0.5">${this._escapeHtml(data.fromName)} <span class="text-slate-400">(${this._escapeHtml(data.fromState || 'India')})</span> wants to be your friend.</div>
                </div>
                <button onclick="this.parentElement.parentElement.remove()" class="text-slate-400 hover:text-white text-xs">✕</button>
            </div>
            <div class="flex gap-2">
                <button onclick="app.respondFriendRequest('${data.fromId}', true); this.parentElement.parentElement.remove();" class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold py-1.5 rounded-xl">Accept ✓</button>
                <button onclick="app.respondFriendRequest('${data.fromId}', false); this.parentElement.parentElement.remove();" class="flex-1 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs font-bold py-1.5 rounded-xl">Decline</button>
            </div>
        `;
        document.body.appendChild(popup);
        setTimeout(() => { if (popup.parentElement) popup.remove(); }, 15000);
    }

    openFriendsModal() {
        if (!this.user.isLoggedIn) {
            alert('Please sign in with Google or Email to add friends and chat!');
            this.openModal('modal-auth');
            return;
        }
        this.backToFriendsList();
        this.sendSocket({ type: 'GET_FRIENDS' });
        this.openModal('modal-friends');
    }

    closeFriendsModal() {
        if (this.voiceManager && this.voiceManager.isRecordingNote) {
            this.voiceManager.stopRecordingNote();
        }
        this.activeChatFriend = null;
        this.closeModal('modal-friends');
    }

    handleFriendsState(data) {
        this.friendsState = {
            friends: data.friends || [],
            incomingRequests: data.incomingRequests || [],
            outgoingRequests: data.outgoingRequests || [],
            onlineUsers: data.onlineUsers || []
        };
        if (data.quota) this.applyProfileSync(data.quota);

        const badge = document.getElementById('friends-badge');
        const reqCount = this.friendsState.incomingRequests.length;
        if (badge) {
            if (reqCount > 0) {
                badge.innerText = reqCount.toString();
                badge.classList.remove('hidden');
            } else {
                badge.classList.add('hidden');
            }
        }

        this.renderFriendsHub();
        if (this.currentView === 'view-lobby' && this.currentLobby) {
            this.renderLobbySlots(this.currentLobby);
        } else if (this.currentView === 'view-game' && this.currentGameState) {
            this.renderGame(this.currentGameState, this.isAutoMoving);
        }
    }

    renderFriendsHub() {
        const reqSection = document.getElementById('friend-requests-section');
        const reqList = document.getElementById('friend-requests-list');
        const friendsList = document.getElementById('friends-list');
        const onlineList = document.getElementById('online-users-list');
        if (!reqSection || !reqList || !friendsList || !onlineList) return;

        // 1. Incoming Requests
        const incoming = this.friendsState.incomingRequests || [];
        if (incoming.length > 0) {
            reqSection.classList.remove('hidden');
            reqSection.classList.add('flex');
            reqList.innerHTML = incoming.map(r => `
                <div class="bg-slate-900 border border-amber-500/40 rounded-2xl p-2.5 flex items-center justify-between">
                    <div>
                        <div class="font-bold text-xs text-white">${r.name}</div>
                        <div class="text-[10px] text-slate-400">${r.state}</div>
                    </div>
                    <div class="flex gap-1.5">
                        <button onclick="app.respondFriendRequest('${r.accountId}', true)" class="bg-emerald-600 hover:bg-emerald-500 text-white text-[10px] font-bold px-2.5 py-1 rounded-lg">Accept</button>
                        <button onclick="app.respondFriendRequest('${r.accountId}', false)" class="bg-slate-700 hover:bg-slate-600 text-slate-300 text-[10px] font-bold px-2 py-1 rounded-lg">Decline</button>
                    </div>
                </div>
            `).join('');
        } else {
            reqSection.classList.add('hidden');
            reqSection.classList.remove('flex');
        }

        // 2. Friends List
        const friends = this.friendsState.friends || [];
        if (friends.length === 0) {
            friendsList.innerHTML = '<div class="text-xs text-slate-500 py-2">No friends yet. Search or add online players below!</div>';
        } else {
            friendsList.innerHTML = friends.map(f => `
                <div class="bg-slate-900/80 border border-slate-700 rounded-2xl p-2.5 flex items-center justify-between gap-2">
                    <div class="flex items-center gap-2.5 overflow-hidden">
                        <span class="w-2.5 h-2.5 rounded-full ${f.online ? 'bg-emerald-400' : 'bg-slate-500'} shrink-0"></span>
                        <div class="truncate">
                            <div class="font-bold text-xs text-white truncate">${f.name}</div>
                            <div class="text-[10px] text-slate-400 truncate">${f.lastMessage || f.state}</div>
                        </div>
                    </div>
                    <div class="flex items-center gap-1.5 shrink-0">
                        ${f.online ? `<button onclick="app.inviteFriendToGame('${f.accountId}')" class="bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-[11px] px-2.5 py-1.5 rounded-xl transition">🎮 Play</button>` : ''}
                        <button onclick="app.openFriendChat('${f.accountId}')" class="bg-amber-500 hover:bg-amber-400 text-slate-950 font-black text-[11px] px-3 py-1.5 rounded-xl transition">
                            💬 Chat
                        </button>
                    </div>
                </div>
            `).join('');
        }

        // 3. Online Players Discovery
        const online = (this.friendsState.onlineUsers || []).filter(u => !this.isFriendOrRequested(u.accountId));
        if (online.length === 0) {
            onlineList.innerHTML = '<div class="text-xs text-slate-500 py-1">No new online players to add right now.</div>';
        } else {
            onlineList.innerHTML = online.map(u => `
                <div class="bg-slate-900/50 border border-slate-800 rounded-xl px-3 py-2 flex items-center justify-between">
                    <div>
                        <div class="font-bold text-xs text-slate-200">${u.name}</div>
                        <div class="text-[10px] text-slate-400">${u.state}</div>
                    </div>
                    <button onclick="app.sendFriendRequest('${u.accountId}')" class="bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-[10px] px-2.5 py-1 rounded-lg">+ Add Friend</button>
                </div>
            `).join('');
        }
    }

    searchUsers() {
        const input = document.getElementById('friend-search-input');
        const q = input ? input.value.trim() : '';
        this.sendSocket({ type: 'SEARCH_USERS', query: q });
    }

    renderSearchResults(users) {
        const box = document.getElementById('friend-search-results');
        if (!box) return;
        if (!users.length) {
            box.innerHTML = '<div class="text-[11px] text-slate-400 text-center py-1">No matching players found.</div>';
            box.classList.remove('hidden');
            box.classList.add('flex');
            return;
        }
        box.innerHTML = users.map(u => {
            const added = this.isFriendOrRequested(u.accountId);
            return `
                <div class="flex items-center justify-between text-xs py-1 px-1">
                    <div>
                        <span class="font-bold text-white">${u.name}</span>
                        <span class="text-[10px] text-slate-400 ml-1">(${u.state})</span>
                    </div>
                    ${added
                        ? '<span class="text-[10px] text-emerald-400 font-bold">Added / Pending</span>'
                        : `<button onclick="app.sendFriendRequest('${u.accountId}')" class="bg-indigo-600 hover:bg-indigo-500 text-white font-bold text-[10px] px-2.5 py-1 rounded-lg">+ Add</button>`}
                </div>
            `;
        }).join('');
        box.classList.remove('hidden');
        box.classList.add('flex');
    }

    sendFriendRequest(targetId) {
        if (!this.user.isLoggedIn) {
            this.openModal('modal-auth');
            return;
        }
        this.sendSocket({ type: 'SEND_FRIEND_REQUEST', targetId });
    }

    respondFriendRequest(requesterId, accept) {
        this.sendSocket({ type: 'RESPOND_FRIEND_REQUEST', requesterId, accept });
    }

    openFriendChat(friendId) {
        const friend = (this.friendsState.friends || []).find(f => f.accountId === friendId);
        if (!friend) return;
        this.activeChatFriend = friend;

        document.getElementById('friends-list-panel').classList.add('hidden');
        const chatPanel = document.getElementById('friend-chat-panel');
        chatPanel.classList.remove('hidden');
        chatPanel.classList.add('flex');

        document.getElementById('chat-friend-name').innerText = friend.name;
        const statusEl = document.getElementById('chat-friend-status');
        statusEl.innerText = friend.online ? '🟢 Online' : '⚪ Offline';
        statusEl.className = friend.online ? 'text-[10px] text-emerald-400' : 'text-[10px] text-slate-400';

        const invBtn = document.getElementById('chat-friend-invite-btn');
        if (invBtn) {
            invBtn.classList.toggle('hidden', !friend.online);
        }

        this.updateFriendQuotaUI();
        this.sendSocket({ type: 'GET_FRIEND_MESSAGES', friendId });
    }

    /* ------------------- PRIVATE ROOMS & FRIEND GAME INVITES ------------------- */
    openPrivateRoomModal() {
        if (!this.user.isLoggedIn) {
            this.openModal('modal-auth');
            return;
        }
        const codeInput = document.getElementById('create-room-code-input');
        if (codeInput && !codeInput.value.trim()) {
            this.fillRandomRoomCode();
        }
        this.openModal('modal-private-room');
    }

    fillRandomRoomCode() {
        const codeInput = document.getElementById('create-room-code-input');
        if (codeInput) {
            codeInput.value = Math.floor(100000 + Math.random() * 900000).toString();
        }
    }

    setPrivateMaxPlayers(n) {
        this.privateMaxPlayers = n;
        document.getElementById('priv-p-2').className = n === 2
            ? 'priv-p-btn bg-indigo-600/40 border-2 border-indigo-400 rounded-xl py-2 text-xs font-bold text-white'
            : 'priv-p-btn bg-slate-700/60 border-2 border-transparent rounded-xl py-2 text-xs font-bold text-slate-300';
        document.getElementById('priv-p-4').className = n === 4
            ? 'priv-p-btn bg-indigo-600/40 border-2 border-indigo-400 rounded-xl py-2 text-xs font-bold text-white'
            : 'priv-p-btn bg-slate-700/60 border-2 border-transparent rounded-xl py-2 text-xs font-bold text-slate-300';
    }

    setPrivatePool(pool, btnEl = null) {
        this.privatePool = pool;
        document.querySelectorAll('.priv-pool-btn').forEach(btn => {
            btn.classList.remove('bg-amber-500/20', 'border-amber-500');
            btn.classList.add('bg-slate-700/60', 'border-transparent');
        });
        const targetBtn = btnEl || (typeof event !== 'undefined' ? event.currentTarget : null);
        if (targetBtn) {
            targetBtn.classList.remove('bg-slate-700/60', 'border-transparent');
            targetBtn.classList.add('bg-amber-500/20', 'border-amber-500');
        }
    }

    _checkPrivateRoomServerReady() {
        if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
            alert('Connecting to game server... Please wait 2 seconds and try again.');
            return false;
        }
        if (this.serverVersion < 3) {
            alert('⚠️ Please restart your Python server window (close old python server.py and run it again) to enable Private Rooms!');
            return false;
        }
        return true;
    }

    createPrivateRoom() {
        if (!this._checkPrivateRoomServerReady()) return;

        const entryFee = Math.floor(this.privatePool / Math.max(1, this.privateMaxPlayers));
        if (this.user.coins < entryFee) {
            alert(`You need at least ${entryFee} coins to enter this room. Watch an ad to get free coins!`);
            this.closeModal('modal-private-room');
            this.openRewardAdModal();
            return;
        }

        const codeInput = document.getElementById('create-room-code-input');
        const customCode = codeInput ? codeInput.value.trim().toUpperCase() : '';
        if (customCode && (customCode.length < 4 || customCode.length > 8 || !/^[A-Z0-9]+$/.test(customCode))) {
            alert('Room Code / Password must be 4 to 8 letters or numbers (e.g. 123456).');
            return;
        }

        this.sendSocket({
            type: 'CREATE_PRIVATE_ROOM',
            pool: this.privatePool,
            maxPlayers: this.privateMaxPlayers,
            roomCode: customCode || null
        });
    }

    joinPrivateRoom(optionalCode = null) {
        if (!this._checkPrivateRoomServerReady()) return;

        const input = document.getElementById('private-room-code-input');
        const code = (optionalCode || (input ? input.value : '')).trim().toUpperCase();
        if (!code) {
            alert('Please enter the 6-digit Room Code.');
            return;
        }
        this.sendSocket({
            type: 'JOIN_PRIVATE_ROOM',
            roomCode: code
        });
    }

    copyRoomCode() {
        const code = document.getElementById('lobby-room-code-text')?.innerText?.trim();
        if (!code) return;
        if (navigator.clipboard) {
            navigator.clipboard.writeText(code).catch(() => {});
        }
        this.showGlobalToast(`📋 Room Code ${code} copied!`);
    }

    getPrivateRoomShareUrl(code) {
        return `${window.location.origin}/?room=${encodeURIComponent(code)}`;
    }

    copyRoomLink() {
        const code = document.getElementById('lobby-room-code-text')?.innerText?.trim();
        if (!code) return;
        const shareUrl = this.getPrivateRoomShareUrl(code);
        if (navigator.clipboard) {
            navigator.clipboard.writeText(shareUrl).catch(() => {});
        }
        this.showGlobalToast(`🔗 Join link copied for Room ${code}!`);
    }

    shareRoomWhatsApp() {
        const code = document.getElementById('lobby-room-code-text')?.innerText?.trim();
        if (!code) return;
        const shareUrl = this.getPrivateRoomShareUrl(code);
        const pool = this.currentLobby?.pool || 100;
        const msg = `🎲 Join my Ludo India match!\nRoom Code: ${code}\nCoin Pool: ${pool} 🪙\nTap to join directly: ${shareUrl}`;
        window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, '_blank', 'noopener,noreferrer');
    }

    tryPendingRoomJoin() {
        if (!this.pendingJoinRoomCode || !this.user.isLoggedIn) return;
        if (this.currentGameState || this.currentLobby) {
            this.pendingJoinRoomCode = null;
            return;
        }
        const code = this.pendingJoinRoomCode;
        this.pendingJoinRoomCode = null;
        if (window.history && window.history.replaceState) {
            window.history.replaceState({}, '', window.location.pathname);
        }
        if (this.socket && this.socket.readyState === WebSocket.OPEN) {
            this.sendSocket({ type: 'JOIN_PRIVATE_ROOM', roomCode: code });
            this.showGlobalToast(`🎯 Joining Private Room ${code}...`);
        }
    }

    initPwaSupport() {
        if ('serviceWorker' in navigator) {
            navigator.serviceWorker.register('/sw.js').catch(() => {});
        }
        window.addEventListener('beforeinstallprompt', (e) => {
            e.preventDefault();
            this.deferredInstallPrompt = e;
            const btn = document.getElementById('install-pwa-btn');
            if (btn) {
                btn.classList.remove('hidden');
                btn.classList.add('flex');
            }
        });
        window.addEventListener('appinstalled', () => {
            this.deferredInstallPrompt = null;
            const btn = document.getElementById('install-pwa-btn');
            if (btn) {
                btn.classList.add('hidden');
                btn.classList.remove('flex');
            }
            this.showGlobalToast('📲 Ludo India App installed!');
        });
    }

    async installPwaApp() {
        if (!this.deferredInstallPrompt) return;
        this.deferredInstallPrompt.prompt();
        const choice = await this.deferredInstallPrompt.userChoice;
        if (choice?.outcome === 'accepted') {
            this.deferredInstallPrompt = null;
        }
    }

    _escapeHtml(str) {
        return String(str ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    updateOnlineStatsUI(stats) {
        if (!stats) return;
        const online = Number(stats.onlineCount ?? 1);
        const playing = Number(stats.playingCount ?? 0);
        const waiting = Number(stats.waitingLobbies ?? 0);
        const parts = [`${online} ${online === 1 ? 'Player' : 'Players'} Online`];
        if (playing > 0) parts.push(`${playing} in Match`);
        if (waiting > 0) parts.push(`${waiting} Open ${waiting === 1 ? 'Room' : 'Rooms'}`);
        const label = parts.join(' • ');
        document.querySelectorAll('.live-online-stats-text').forEach((el) => {
            el.innerText = label;
        });
    }

    renderGlobalChat() {
        const feed = document.getElementById('global-chat-feed');
        if (!feed) return;
        const msgs = this.globalChatMessages || [];
        if (!msgs.length) {
            feed.innerHTML = '<div class="text-[11px] text-slate-500 text-center my-auto">Say Hi to see who is online right now! 👋</div>';
            return;
        }

        const myAccOrId = this.user.accountId || this.user.id;
        feed.innerHTML = msgs.map((m) => {
            const isMe = myAccOrId && m.fromId === myAccOrId;
            const timeStr = m.timestamp
                ? new Date(m.timestamp * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
                : '';
            const joinBtn = m.roomCode
                ? `<button onclick="app.joinRoomFromGlobalChat('${this._escapeHtml(m.roomCode)}')" class="mt-1 inline-flex items-center gap-1 bg-emerald-600 hover:bg-emerald-500 text-white text-[10px] font-black px-2.5 py-1 rounded-lg shadow transition">🎮 Join Room #${this._escapeHtml(m.roomCode)}</button>`
                : '';
            return `
                <div class="rounded-xl px-2.5 py-1.5 border ${isMe ? 'bg-indigo-950/60 border-indigo-500/40 ml-4' : 'bg-slate-800/80 border-slate-700/70 mr-4'}">
                    <div class="flex items-center justify-between gap-2 text-[10px]">
                        <span class="font-bold ${isMe ? 'text-indigo-300' : 'text-amber-300'} truncate">
                            ${this._escapeHtml(m.fromName || 'Player')}
                            <span class="text-[9px] text-slate-400 font-normal">• ${this._escapeHtml(m.state || 'All India')}</span>
                        </span>
                        <span class="text-[9px] text-slate-500 shrink-0">${timeStr}</span>
                    </div>
                    <div class="text-xs text-slate-100 mt-0.5 break-words">${this._escapeHtml(m.text)}</div>
                    ${joinBtn}
                </div>
            `;
        }).join('');
        feed.scrollTop = feed.scrollHeight;
    }

    sendGlobalChat(presetText = null, shareCurrentRoom = false) {
        const input = document.getElementById('global-chat-input');
        const text = (presetText !== null ? presetText : (input ? input.value : '')).trim();
        if (!text) return;

        const sent = this.sendSocket({
            type: 'SEND_GLOBAL_CHAT',
            text,
            shareCurrentRoom
        });
        if (sent && presetText === null && input) {
            input.value = '';
        }
    }

    announceLobbyInGlobalChat() {
        if (!this.currentLobby) return;
        const lob = this.currentLobby;
        const msg = lob.isPrivate && lob.roomCode
            ? `📢 Looking for players! Join my Private Room (${lob.pool}🪙 • ${lob.players.length}/${lob.maxPlayers} ready)!`
            : `📢 Waiting in ${lob.state} Public Room (${lob.pool}🪙 • ${lob.players.length}/${lob.maxPlayers}) — join via Play Online!`;
        this.sendGlobalChat(msg, true);
        this.showGlobalToast('📢 Posted room invite to Global Open Chat!');
    }

    joinRoomFromGlobalChat(roomCode) {
        if (!roomCode) return;
        const code = String(roomCode).trim().toUpperCase();
        if (!this.user.isLoggedIn) {
            this.pendingJoinRoomCode = code;
            this.showGlobalToast(`🔐 Sign in to join Room ${code}!`);
            this.openAuthModal(false);
            return;
        }
        this.joinPrivateRoom(code);
    }

    async openLeaderboardModal() {
        this.openModal('modal-leaderboard');
        const listEl = document.getElementById('leaderboard-list');
        if (listEl) {
            listEl.innerHTML = '<div class="text-xs text-slate-400 text-center py-6">Loading rankings...</div>';
        }
        try {
            const q = this.user.accountId ? `?accountId=${encodeURIComponent(this.user.accountId)}` : '';
            const resp = await fetch(`/api/leaderboard${q}`);
            if (resp.ok) {
                const data = await resp.json();
                this.renderLeaderboard(data);
                return;
            }
        } catch (e) {}
        this.sendSocket({ type: 'GET_LEADERBOARD' });
    }

    renderLeaderboard(data) {
        const listEl = document.getElementById('leaderboard-list');
        const myRankEl = document.getElementById('leaderboard-my-rank');
        if (!listEl) return;

        const rows = data?.leaderboard || [];
        const myRank = data?.myRank || null;

        if (myRankEl) {
            if (myRank) {
                myRankEl.classList.remove('hidden');
                myRankEl.innerHTML = `
                    <div class="flex items-center justify-between text-xs">
                        <div>
                            <div class="text-[10px] text-indigo-300 font-bold uppercase">Your All-India Rank</div>
                            <div class="font-black text-white mt-0.5">#${myRank.position} • ${this._escapeHtml(myRank.name)} (${myRank.tier?.icon || '🥉'} ${this._escapeHtml(myRank.tier?.label || 'Bronze')})</div>
                        </div>
                        <div class="text-right">
                            <div class="font-black text-emerald-400">${myRank.wins} Wins (${myRank.winRate}%)</div>
                            <div class="text-[10px] text-amber-300">🪙 ${Number(myRank.coins || 0).toLocaleString()}</div>
                        </div>
                    </div>
                `;
            } else {
                myRankEl.classList.add('hidden');
            }
        }

        if (!rows.length) {
            listEl.innerHTML = '<div class="text-xs text-slate-400 text-center py-6">No ranked players yet. Play a multiplayer match to claim #1!</div>';
            return;
        }

        const medals = { 1: '👑', 2: '🥈', 3: '🥉' };
        listEl.innerHTML = rows.map((r) => {
            const isMe = this.user.accountId && r.accountId === this.user.accountId;
            const rankBadge = medals[r.position] || `#${r.position}`;
            const rowStyle = r.position === 1
                ? 'bg-amber-500/15 border-amber-400/50'
                : (isMe ? 'bg-indigo-500/15 border-indigo-400/50' : 'bg-slate-900/70 border-slate-700');

            return `
                <div class="border ${rowStyle} rounded-2xl px-3 py-2.5 flex items-center justify-between gap-2">
                    <div class="flex items-center gap-2.5 overflow-hidden">
                        <span class="w-7 text-center font-black text-sm shrink-0">${rankBadge}</span>
                        <div class="truncate">
                            <div class="text-xs font-bold text-white truncate">
                                ${this._escapeHtml(r.name)} ${isMe ? '<span class="text-emerald-400">(You)</span>' : ''}
                            </div>
                            <div class="text-[10px] text-slate-400 truncate">
                                ${r.tier?.icon || '🥉'} ${this._escapeHtml(r.tier?.label || 'Bronze')} • ${this._escapeHtml(r.state || 'All India')} • ⚔️ ${r.captures}
                            </div>
                        </div>
                    </div>
                    <div class="text-right shrink-0">
                        <div class="text-xs font-black text-emerald-400">${r.wins}W / ${r.matches}M</div>
                        <div class="text-[10px] text-amber-300 font-bold">🪙 ${Number(r.coins || 0).toLocaleString()}</div>
                    </div>
                </div>
            `;
        }).join('');
    }

    inviteFriendToGame(friendAccountId) {
        if (!this.user.isLoggedIn) {
            this.openModal('modal-auth');
            return;
        }
        this.closeModal('modal-friends');
        this.sendSocket({
            type: 'INVITE_FRIEND_TO_GAME',
            friendAccountId,
            pool: 100,
            maxPlayers: 2
        });
    }

    inviteActiveFriendToGame() {
        if (this.activeChatFriend) {
            this.inviteFriendToGame(this.activeChatFriend.accountId);
        }
    }

    showGameInvitePopup(data) {
        window.soundEngine.playVictory();
        const existing = document.getElementById('game-invite-popup');
        if (existing) existing.remove();

        const popup = document.createElement('div');
        popup.id = 'game-invite-popup';
        popup.className = 'fixed bottom-5 left-5 z-[60] bg-slate-900 border-2 border-indigo-400 rounded-2xl p-4 shadow-2xl max-w-xs w-full flex flex-col gap-2.5';
        popup.innerHTML = `
            <div class="flex items-start justify-between gap-2">
                <div>
                    <div class="text-xs font-black text-indigo-300">🎮 Ludo Match Invite!</div>
                    <div class="text-xs text-white font-semibold mt-0.5">
                        ${this._escapeHtml(data.fromName)} invited you to play!
                    </div>
                    <div class="text-[10px] text-amber-300 font-bold mt-0.5">
                        ${data.maxPlayers} Players • 🪙 ${data.pool} Pool • Code: ${this._escapeHtml(data.roomCode)}
                    </div>
                </div>
                <button onclick="this.parentElement.parentElement.remove()" class="text-slate-400 hover:text-white text-xs">✕</button>
            </div>
            <div class="flex gap-2">
                <button onclick="app.joinPrivateRoom('${data.roomCode}'); this.parentElement.parentElement.remove();" class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold py-2 rounded-xl">Join Match ✓</button>
                <button onclick="app.sendSocket({type:'DECLINE_GAME_INVITE', fromAccountId:'${data.fromAccountId}'}); this.parentElement.parentElement.remove();" class="flex-1 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs font-bold py-2 rounded-xl">Decline</button>
            </div>
        `;
        document.body.appendChild(popup);
        setTimeout(() => { if (popup.parentElement) popup.remove(); }, 20000);
    }

    backToFriendsList() {
        this.activeChatFriend = null;
        const listPanel = document.getElementById('friends-list-panel');
        const chatPanel = document.getElementById('friend-chat-panel');
        if (listPanel) listPanel.classList.remove('hidden');
        if (chatPanel) {
            chatPanel.classList.add('hidden');
            chatPanel.classList.remove('flex');
        }
    }

    updateFriendQuotaUI() {
        const tEl = document.getElementById('friend-daily-text-quota');
        const vEl = document.getElementById('friend-daily-voice-quota');
        if (tEl) tEl.innerText = `💬 Texts left today: ${this.user.dailyTextsLeft}/20`;
        if (vEl) vEl.innerText = `🎙️ Voice left today: ${this.user.dailyVoicesLeft}/5`;
    }

    renderFriendMessages(friendId, messages) {
        if (!this.activeChatFriend || this.activeChatFriend.accountId !== friendId) return;
        const feed = document.getElementById('friend-chat-messages');
        if (!feed) return;

        if (!messages.length) {
            feed.innerHTML = '<div class="text-xs text-slate-500 text-center my-auto">Say hi to your friend! Daily limit: 20 texts & 5 voice notes.</div>';
            return;
        }

        feed.innerHTML = messages.map(m => this._buildFriendMsgBubble(m)).join('');
        feed.scrollTop = feed.scrollHeight;
    }

    handleIncomingFriendMessage(friendId, msg) {
        if (this.activeChatFriend && this.activeChatFriend.accountId === friendId) {
            const feed = document.getElementById('friend-chat-messages');
            if (feed) {
                if (feed.innerText.includes('Say hi to your friend')) feed.innerHTML = '';
                feed.insertAdjacentHTML('beforeend', this._buildFriendMsgBubble(msg));
                feed.scrollTop = feed.scrollHeight;
            }
        } else if (msg && msg.fromId !== this.user.accountId) {
            const preview = msg.kind === 'voice' ? '🎙️ Sent a voice note' : msg.text;
            this.showGlobalToast(`💬 ${msg.fromName}: ${preview}`);
            window.soundEngine.playTokenMove();
        }
    }

    _buildFriendMsgBubble(m) {
        const isMine = m.fromId === this.user.accountId;
        const align = isMine ? 'self-end bg-indigo-600 text-white' : 'self-start bg-slate-700 text-slate-100';
        const body = m.kind === 'voice'
            ? `<div class="flex flex-col gap-1">
                   <span class="text-[10px] opacity-80 font-bold">🎙️ Voice Note</span>
                   <audio controls src="${m.audioData}" class="h-8 w-48 sm:w-56"></audio>
               </div>`
            : `<div class="text-xs break-words">${this._escapeHtml(m.text)}</div>`;
        return `<div class="max-w-[82%] rounded-2xl px-3 py-2 shadow ${align}">${body}</div>`;
    }

    _escapeHtml(str) {
        return (str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    sendFriendText() {
        if (!this.activeChatFriend) return;
        const input = document.getElementById('friend-dm-input');
        const text = input ? input.value.trim() : '';
        if (!text) return;
        this.sendSocket({
            type: 'SEND_FRIEND_MESSAGE',
            friendId: this.activeChatFriend.accountId,
            kind: 'text',
            text
        });
        input.value = '';
    }

    async toggleFriendVoiceRecord() {
        if (!this.activeChatFriend || !this.voiceManager) return;
        const btn = document.getElementById('friend-voice-record-btn');

        if (this.voiceManager.isRecordingNote) {
            this.voiceManager.stopRecordingNote();
            return;
        }

        if (this.user.dailyVoicesLeft <= 0) {
            alert('Daily limit reached! You can send up to 5 voice notes per day.');
            return;
        }

        const friendId = this.activeChatFriend.accountId;
        const started = await this.voiceManager.startRecordingNote(
            (audioDataUrl) => {
                this.sendSocket({
                    type: 'SEND_FRIEND_MESSAGE',
                    friendId,
                    kind: 'voice',
                    audioData: audioDataUrl
                });
            },
            () => {
                if (btn) {
                    btn.className = 'bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs px-3 py-2.5 rounded-xl transition flex items-center gap-1';
                    btn.innerHTML = '<span>🎙️</span>';
                }
            }
        );

        if (started && btn) {
            btn.className = 'bg-rose-600 hover:bg-rose-500 text-white font-bold text-xs px-3 py-2.5 rounded-xl transition flex items-center gap-1 animate-pulse';
            btn.innerHTML = '<span>⏹️</span>';
        }
    }

    showGlobalToast(message) {
        const ticker = document.getElementById('action-ticker');
        if (ticker) ticker.innerText = message;
        const toast = document.createElement('div');
        toast.className = 'fixed bottom-5 right-5 z-50 bg-slate-900 border-2 border-amber-400 text-white text-xs font-bold px-4 py-2.5 rounded-2xl shadow-2xl';
        toast.innerText = message;
        document.body.appendChild(toast);
        setTimeout(() => toast.remove(), 3000);
    }

    /* ------------------- REWARDED ADS SIMULATOR ------------------- */
    openRewardAdModal() {
        this.openModal('modal-reward-ad');
        const claimBtn = document.getElementById('ad-claim-btn');
        const statusText = document.getElementById('ad-status-text');

        claimBtn.disabled = true;
        claimBtn.className = 'w-full bg-slate-700 text-slate-400 font-bold py-3 rounded-2xl transition text-sm';
        let count = 5;
        claimBtn.innerText = `Claim Reward (${count}s)`;
        statusText.innerText = `Playing ad (${count}s)...`;

        const timer = setInterval(() => {
            count--;
            if (count > 0) {
                claimBtn.innerText = `Claim Reward (${count}s)`;
                statusText.innerText = `Playing ad (${count}s)...`;
            } else {
                clearInterval(timer);
                claimBtn.disabled = false;
                claimBtn.className = "w-full bg-gradient-to-r from-emerald-500 to-teal-500 hover:scale-105 active:scale-95 text-white font-extrabold py-3 rounded-2xl shadow-lg transition text-sm cursor-pointer";
                claimBtn.innerText = "CLAIM +200 COINS 🪙";
                statusText.innerText = "Ad completed! Tap to claim your coins.";
                window.soundEngine.playVictory();
            }
        }, 1000);
    }

    claimAdReward() {
        if (this.user.isLoggedIn && this.user.accountId) {
            this.sendSocket({ type: 'CLAIM_AD_REWARD' });
        } else {
            this.user.coins += 200;
            this.updateProfileUI();
        }
        this.closeModal('modal-reward-ad');
        alert('🎉 Congratulations! 200 Coins added to your wallet!');
    }

    handleGameOver(gameState) {
        const title = document.getElementById('game-over-title');
        const desc = document.getElementById('game-over-desc');
        const prize = document.getElementById('game-over-prize');
        const lbContainer = document.getElementById('game-over-leaderboard');

        const leaderboard = gameState.leaderboard || [...gameState.players].sort((a, b) => (a.rank || 999) - (b.rank || 999));
        const me = leaderboard.find(p => p.id === this.user.id);
        const myEarnings = me ? (me.coinsEarned || 0) : 0;

        if (me && me.rank === 1) {
            title.innerText = "🎉 YOU WON 1ST PLACE!";
            desc.innerText = "Congratulations Champion! You dominated the board!";
            window.soundEngine.playVictory();
        } else if (myEarnings > 0) {
            title.innerText = `🏅 Finished #${me.rank}!`;
            desc.innerText = `Winner: ${gameState.winner ? gameState.winner.name : 'Champion'}`;
            window.soundEngine.playVictory();
        } else {
            title.innerText = "Match Leaderboard";
            desc.innerText = `Winner: ${gameState.winner ? gameState.winner.name : 'Opponent'}`;
        }

        // Only credit locally in guest practice (multiplayer prizes are credited by server PROFILE_SYNC)
        const isGuestGame = gameState.roomId && gameState.roomId.startsWith('guest_game_');
        if (myEarnings > 0 && (isGuestGame || !this.user.accountId)) {
            this.user.coins += myEarnings;
            this.updateProfileUI();
        }
        prize.innerText = `+${myEarnings.toLocaleString()} Coins 🪙`;

        const colorDots = {
            red: 'bg-rose-500',
            green: 'bg-emerald-500',
            yellow: 'bg-amber-500',
            blue: 'bg-blue-500'
        };
        const rankIcons = { 1: '👑', 2: '🥈', 3: '🥉', 4: '4th' };

        if (lbContainer) {
            lbContainer.innerHTML = leaderboard.map((p, idx) => {
                const rank = p.rank || (idx + 1);
                const icon = rankIcons[rank] || `#${rank}`;
                const isMe = p.id === this.user.id;
                const earned = p.coinsEarned || 0;
                const rowHighlight = rank === 1
                    ? 'bg-amber-500/15 border-amber-500/60'
                    : (isMe ? 'bg-indigo-500/15 border-indigo-400/50' : 'bg-slate-900/70 border-slate-700');
                const addBtn = (!p.isBot && !isMe && this.user.isLoggedIn && p.accountId)
                    ? this.getFriendActionHtml(p.accountId)
                    : '';

                return `
                    <div class="border ${rowHighlight} rounded-2xl px-3 py-2.5 flex items-center justify-between">
                        <div class="flex items-center gap-2.5 overflow-hidden">
                            <span class="w-7 text-center font-black text-base shrink-0">${icon}</span>
                            <span class="w-3 h-3 rounded-full ${colorDots[p.color] || 'bg-slate-400'} shrink-0"></span>
                            <div class="truncate">
                                <div class="font-bold text-xs text-white truncate flex items-center">
                                    <span>${p.name} ${isMe ? '<span class="text-emerald-400">(You)</span>' : ''}</span>
                                    ${addBtn}
                                </div>
                                <div class="text-[10px] text-slate-400">${p.state || 'All India'} • 🏠 ${p.finishedCount}/4</div>
                            </div>
                        </div>
                        <div class="font-extrabold text-xs ${earned > 0 ? 'text-emerald-400' : 'text-slate-500'} shrink-0">
                            ${earned > 0 ? `+${earned.toLocaleString()} 🪙` : '0 🪙'}
                        </div>
                    </div>
                `;
            }).join('');
        }

        this.openModal('modal-game-over');
    }

    renderChanceDotsHtml(chancesLeft, maxChances = 3, compact = false) {
        const left = Math.max(0, Math.min(maxChances, chancesLeft));
        const activeColor = left >= 3
            ? 'bg-emerald-400 shadow-[0_0_5px_rgba(52,211,153,0.75)]'
            : (left === 2
                ? 'bg-amber-400 shadow-[0_0_5px_rgba(251,191,36,0.75)]'
                : 'bg-rose-500 animate-pulse shadow-[0_0_6px_rgba(244,63,94,0.85)]');
        const dotSize = compact ? 'w-1.5 h-1.5' : 'w-2 h-2';
        let dots = '';
        for (let i = 0; i < maxChances; i++) {
            const cls = i < left ? activeColor : 'bg-slate-600/60 border border-slate-500/70';
            dots += `<span class="${dotSize} rounded-full inline-block ${cls}"></span>`;
        }
        return dots;
    }

    startTurnCountdown(gameState) {
        this.stopTurnCountdown();
        const textEl = document.getElementById('turn-timer-text');
        const pillEl = document.getElementById('turn-timer-pill');
        const chancesWrap = document.getElementById('turn-chances-wrap');
        const chancesDots = document.getElementById('turn-chances-dots');
        const chancesCount = document.getElementById('turn-chances-count');
        if (!textEl || !pillEl) return;

        if (!gameState || gameState.gameOver) {
            textEl.innerText = '--';
            if (chancesWrap) chancesWrap.classList.add('hidden');
            return;
        }

        const currPlayer = gameState.players?.[gameState.currentPlayerIndex];
        if (chancesWrap && chancesDots && chancesCount) {
            if (!currPlayer || currPlayer.isBot) {
                chancesWrap.classList.add('hidden');
            } else {
                const missed = Number(currPlayer.missedTurns || 0);
                const left = Math.max(0, 3 - missed);
                chancesWrap.classList.remove('hidden');
                chancesDots.innerHTML = this.renderChanceDotsHtml(left, 3, false);
                chancesCount.innerText = `${left}/3`;
                chancesCount.className = left === 1 ? 'text-rose-300 font-black' : (left === 2 ? 'text-amber-300 font-black' : '');
            }
        }

        const remaining = gameState.turnRemainingSeconds ?? gameState.turnTimeoutSeconds ?? 60;
        this.turnCountdownEndMs = Date.now() + Math.max(0, Number(remaining)) * 1000;

        const updateTimerDisplay = () => {
            const secs = Math.max(0, Math.ceil((this.turnCountdownEndMs - Date.now()) / 1000));
            textEl.innerText = `${secs}s`;
            if (secs <= 10) {
                pillEl.className = 'inline-flex items-center gap-1.5 bg-rose-500/25 border border-rose-500 text-rose-300 text-xs font-black px-2.5 py-0.5 rounded-full font-mono animate-pulse';
            } else if (secs <= 25) {
                pillEl.className = 'inline-flex items-center gap-1.5 bg-amber-500/20 border border-amber-500/60 text-amber-300 text-xs font-black px-2.5 py-0.5 rounded-full font-mono';
            } else {
                pillEl.className = 'inline-flex items-center gap-1.5 bg-emerald-500/20 border border-emerald-500/40 text-emerald-300 text-xs font-black px-2.5 py-0.5 rounded-full font-mono';
            }
        };

        updateTimerDisplay();
        this.turnTimerInterval = setInterval(updateTimerDisplay, 250);
    }

    stopTurnCountdown() {
        if (this.turnTimerInterval) {
            clearInterval(this.turnTimerInterval);
            this.turnTimerInterval = null;
        }
    }

    updateRewardsBadge(canClaim, canSpin) {
        const badge = document.getElementById('rewards-badge');
        if (!badge) return;
        const claimable = canClaim ?? this.rewardsState?.canClaimDaily;
        const spinnable = canSpin ?? this.rewardsState?.canSpin;
        if (claimable || spinnable) {
            badge.classList.remove('hidden');
        } else {
            badge.classList.add('hidden');
        }
    }

    openRewardsModal() {
        if (!this.user.isLoggedIn || !this.user.accountId) {
            this.showGlobalToast('🎁 Please sign in or register first to claim daily rewards!');
            this.openModal('modal-auth');
            return;
        }
        this.sendSocket({ type: 'GET_REWARDS_STATUS' });
        this.renderRewardsHub();
        this.openModal('modal-rewards-hub');
    }

    renderRewardsHub() {
        const grid = document.getElementById('daily-streak-grid');
        const streakBadge = document.getElementById('daily-streak-badge');
        const claimBtn = document.getElementById('claim-daily-btn');
        const labelsContainer = document.getElementById('spin-wheel-labels');
        const spinBtn = document.getElementById('spin-wheel-btn');
        if (!grid || !claimBtn || !labelsContainer || !spinBtn) return;

        const r = this.rewardsState || {
            canClaimDaily: false,
            streakDay: 0,
            nextDay: 1,
            streakRewards: [100, 150, 200, 300, 400, 500, 1000],
            canSpin: false,
            spinSlices: [50, 100, 200, 500, 75, 150, 300, 1000],
        };

        if (streakBadge) {
            streakBadge.innerText = `Day ${r.streakDay || 0}/7`;
        }

        const rewards = r.streakRewards || [100, 150, 200, 300, 400, 500, 1000];
        grid.innerHTML = rewards.map((amt, idx) => {
            const day = idx + 1;
            const claimed = day < r.nextDay || (!r.canClaimDaily && day <= r.streakDay);
            const isToday = r.canClaimDaily && day === r.nextDay;
            const spanClass = day === 7 ? 'col-span-2' : '';
            const cardStyle = isToday
                ? 'bg-amber-500/20 border-amber-400 text-amber-200 ring-2 ring-amber-400/60'
                : (claimed ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-300' : 'bg-slate-800/80 border-slate-700 text-slate-400');

            return `
                <div class="${spanClass} border ${cardStyle} rounded-xl p-2 text-center">
                    <div class="text-[10px] font-bold">Day ${day}</div>
                    <div class="text-xs font-black mt-0.5">+${amt} 🪙</div>
                    <div class="text-[9px] mt-0.5">${claimed ? '✅ Claimed' : (isToday ? '🎁 Ready' : '🔒')}</div>
                </div>
            `;
        }).join('');

        if (r.canClaimDaily) {
            claimBtn.disabled = false;
            claimBtn.className = 'w-full bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-400 hover:to-orange-400 text-slate-950 font-black py-2.5 rounded-xl text-xs shadow transition cursor-pointer';
            claimBtn.innerText = `🎁 Claim Day ${r.nextDay} Bonus (+${rewards[(r.nextDay || 1) - 1] || 100} 🪙)`;
        } else {
            claimBtn.disabled = true;
            claimBtn.className = 'w-full bg-slate-700 text-slate-400 font-bold py-2.5 rounded-xl text-xs cursor-not-allowed';
            claimBtn.innerText = '✅ Today\'s Bonus Claimed (Come back tomorrow)';
        }

        const slices = r.spinSlices || [50, 100, 200, 500, 75, 150, 300, 1000];
        labelsContainer.innerHTML = slices.map((val, idx) => {
            const angle = idx * 45 + 22.5;
            return `
                <div class="absolute inset-0 flex items-start justify-center pt-3 pointer-events-none" style="transform: rotate(${angle}deg);">
                    <span class="text-[11px] font-black text-white drop-shadow-[0_1px_2px_rgba(0,0,0,0.9)]">${val}</span>
                </div>
            `;
        }).join('');

        if (this.isSpinning) {
            spinBtn.disabled = true;
            spinBtn.className = 'w-full bg-slate-700 text-amber-300 font-black py-3 rounded-xl text-xs cursor-wait';
            spinBtn.innerText = '🎡 Spinning...';
        } else if (r.canSpin) {
            spinBtn.disabled = false;
            spinBtn.className = 'w-full bg-gradient-to-r from-emerald-500 to-teal-500 hover:from-emerald-400 hover:to-teal-400 text-white font-black py-3 rounded-xl text-xs shadow-lg transition cursor-pointer';
            spinBtn.innerText = '🎡 SPIN NOW (1 Free Daily)';
        } else {
            spinBtn.disabled = true;
            spinBtn.className = 'w-full bg-slate-700 text-slate-400 font-bold py-3 rounded-xl text-xs cursor-not-allowed';
            spinBtn.innerText = '⏳ Daily Spin Used (Resets at Midnight UTC)';
        }
    }

    claimDailyBonus() {
        if (!this.user.isLoggedIn || !this.user.accountId) return;
        this.sendSocket({ type: 'CLAIM_DAILY_BONUS' });
    }

    spinLuckyWheel() {
        if (!this.user.isLoggedIn || !this.user.accountId || this.isSpinning) return;
        if (this.rewardsState && !this.rewardsState.canSpin) return;
        this.isSpinning = true;
        this.renderRewardsHub();
        this.sendSocket({ type: 'SPIN_LUCKY_WHEEL' });
    }

    handleSpinResult(data) {
        const wheel = document.getElementById('lucky-spin-wheel');
        const idx = Number(data?.sliceIndex ?? 0);
        const targetMod = (360 - (idx * 45 + 22.5) + 360) % 360;
        const currentMod = ((this.wheelRotation % 360) + 360) % 360;
        const delta = (targetMod - currentMod + 360) % 360;
        this.wheelRotation += 5 * 360 + delta;

        if (wheel) {
            wheel.style.transform = `rotate(${this.wheelRotation}deg)`;
        }

        setTimeout(() => {
            this.isSpinning = false;
            if (data?.profile) this.applyProfileSync(data.profile);
            this.showGlobalToast(data?.message || `🎉 Lucky Spin won +${data?.prize || 0} coins!`);
            window.soundEngine?.playVictory?.();
            this.sendSocket({ type: 'GET_REWARDS_STATUS' });
        }, 4100);
    }

    exitGame() {
        if (!this.currentGameState) {
            this.showHome();
            return;
        }
        const isGuest = this.currentGameState.roomId && this.currentGameState.roomId.startsWith('guest_game_');
        const msg = isGuest
            ? 'Exit this practice match and return to Home?'
            : 'Exit this match and return to Home?\n\n⚠️ Warning: Entry coins will NOT be refunded and you will be removed from the game.';
        if (confirm(msg)) {
            this.showHome();
        }
    }
}

// Instantiate App
window.addEventListener('DOMContentLoaded', () => {
    window.app = new DesiLudoApp();
});
