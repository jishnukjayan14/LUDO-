/**
 * Indian Ludo Board Coordinate System & Renderer
 * 15x15 standard grid with precise mathematical mapping
 */

const BOARD_COORDS = {
    // 52 Main Track Cells: [col, row]
    track: [
        [1, 6],   // 0: Red Start
        [2, 6],   // 1
        [3, 6],   // 2
        [4, 6],   // 3
        [5, 6],   // 4
        [6, 5],   // 5
        [6, 4],   // 6
        [6, 3],   // 7
        [6, 2],   // 8: Safe Star
        [6, 1],   // 9
        [6, 0],   // 10
        [7, 0],   // 11
        [8, 0],   // 12
        [8, 1],   // 13: Green Start
        [8, 2],   // 14
        [8, 3],   // 15
        [8, 4],   // 16
        [8, 5],   // 17
        [9, 6],   // 18
        [10, 6],  // 19
        [11, 6],  // 20
        [12, 6],  // 21: Safe Star
        [13, 6],  // 22
        [14, 6],  // 23
        [14, 7],  // 24
        [14, 8],  // 25
        [13, 8],  // 26: Yellow Start
        [12, 8],  // 27
        [11, 8],  // 28
        [10, 8],  // 29
        [9, 8],   // 30
        [8, 9],   // 31
        [8, 10],  // 32
        [8, 11],  // 33
        [8, 12],  // 34: Safe Star
        [8, 13],  // 35
        [8, 14],  // 36
        [7, 14],  // 37
        [6, 14],  // 38
        [6, 13],  // 39: Blue Start
        [6, 12],  // 40
        [6, 11],  // 41
        [6, 10],  // 42
        [6, 9],   // 43
        [5, 8],   // 44
        [4, 8],   // 45
        [3, 8],   // 46
        [2, 8],   // 47: Safe Star
        [1, 8],   // 48
        [0, 8],   // 49
        [0, 7],   // 50
        [0, 6]    // 51
    ],

    // Home lanes (steps 51 to 55)
    homeLanes: {
        red:    [[1, 7], [2, 7], [3, 7], [4, 7], [5, 7]],
        green:  [[7, 1], [7, 2], [7, 3], [7, 4], [7, 5]],
        yellow: [[13, 7], [12, 7], [11, 7], [10, 7], [9, 7]],
        blue:   [[7, 13], [7, 12], [7, 11], [7, 10], [7, 9]]
    },

    // Home Centers (step 56)
    homeCenters: {
        red:    [6.2, 7],
        green:  [7, 6.2],
        yellow: [7.8, 7],
        blue:   [7, 7.8]
    },

    // Base Token Positions (centered in the 4 quadrant circles)
    bases: {
        red:    [[1.45, 1.45], [3.55, 1.45], [1.45, 3.55], [3.55, 3.55]],
        green:  [[10.45, 1.45], [12.55, 1.45], [10.45, 3.55], [12.55, 3.55]],
        yellow: [[10.45, 10.45], [12.55, 10.45], [10.45, 12.55], [12.55, 12.55]],
        blue:   [[1.45, 10.45], [3.55, 10.45], [1.45, 12.55], [3.55, 12.55]]
    },

    safeCells: [0, 8, 13, 21, 26, 34, 39, 47]
};

const START_CELLS = {
    red: 0,
    green: 13,
    yellow: 26,
    blue: 39
};

class LudoBoardRenderer {
    constructor(containerId, onTokenClickCallback) {
        this.container = document.getElementById(containerId);
        this.onTokenClick = onTokenClickCallback;
        this.tokenElements = {};
        this.renderBoard();
    }

    renderBoard() {
        this.container.innerHTML = `
            <div class="relative w-full aspect-square max-w-[580px] mx-auto bg-white rounded-2xl shadow-2xl overflow-hidden border-4 border-slate-800 select-none">
                <!-- 15x15 Grid Layout -->
                <div class="absolute inset-0 grid grid-cols-15 grid-rows-15 w-full h-full" id="board-grid">
                    <!-- Quadrants (Bases) -->
                    <!-- Top-Left: RED BASE -->
                    <div class="col-span-6 row-span-6 bg-rose-500 p-3.5 flex items-center justify-center border-b-2 border-r-2 border-slate-800 relative">
                        <div class="w-full h-full bg-white rounded-xl shadow-inner p-3 grid grid-cols-2 grid-rows-2 gap-3 items-center justify-items-center">
                            <div class="w-9 h-9 rounded-full bg-rose-200 border-2 border-rose-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-rose-200 border-2 border-rose-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-rose-200 border-2 border-rose-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-rose-200 border-2 border-rose-500 shadow"></div>
                        </div>
                        <div id="base-rank-red" class="hidden absolute inset-2 z-30 rounded-xl bg-slate-950/75 backdrop-blur-sm flex-col items-center justify-center text-center p-2 pointer-events-none"></div>
                    </div>

                    <!-- Top Center: GREEN ARM (Cols 6-8, Rows 0-5) -->
                    <div class="col-span-3 row-span-6 grid grid-cols-3 grid-rows-6 border-b-2 border-slate-800" id="top-arm"></div>

                    <!-- Top-Right: GREEN BASE -->
                    <div class="col-span-6 row-span-6 bg-emerald-500 p-3.5 flex items-center justify-center border-b-2 border-l-2 border-slate-800 relative">
                        <div class="w-full h-full bg-white rounded-xl shadow-inner p-3 grid grid-cols-2 grid-rows-2 gap-3 items-center justify-items-center">
                            <div class="w-9 h-9 rounded-full bg-emerald-200 border-2 border-emerald-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-emerald-200 border-2 border-emerald-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-emerald-200 border-2 border-emerald-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-emerald-200 border-2 border-emerald-500 shadow"></div>
                        </div>
                        <div id="base-rank-green" class="hidden absolute inset-2 z-30 rounded-xl bg-slate-950/75 backdrop-blur-sm flex-col items-center justify-center text-center p-2 pointer-events-none"></div>
                    </div>

                    <!-- Middle Left: RED ARM (Cols 0-5, Rows 6-8) -->
                    <div class="col-span-6 row-span-3 grid grid-cols-6 grid-rows-3 border-r-2 border-slate-800" id="left-arm"></div>

                    <!-- Center 3x3 Home Finish Area -->
                    <div class="col-span-3 row-span-3 relative bg-amber-100 flex items-center justify-center overflow-hidden border border-slate-800">
                        <!-- 4 Triangles for 4 Colors -->
                        <div class="absolute inset-0" style="clip-path: polygon(0% 0%, 50% 50%, 0% 100%); background: #f43f5e;"></div>
                        <div class="absolute inset-0" style="clip-path: polygon(0% 0%, 100% 0%, 50% 50%); background: #10b981;"></div>
                        <div class="absolute inset-0" style="clip-path: polygon(100% 0%, 100% 100%, 50% 50%); background: #f59e0b;"></div>
                        <div class="absolute inset-0" style="clip-path: polygon(0% 100%, 100% 100%, 50% 50%); background: #3b82f6;"></div>
                        <div class="relative z-10 w-9 h-9 rounded-full bg-white/90 backdrop-blur shadow-md flex items-center justify-center font-bold text-amber-600 text-sm">
                            🏆
                        </div>
                    </div>

                    <!-- Middle Right: YELLOW ARM (Cols 9-14, Rows 6-8) -->
                    <div class="col-span-6 row-span-3 grid grid-cols-6 grid-rows-3 border-l-2 border-slate-800" id="right-arm"></div>

                    <!-- Bottom-Left: BLUE BASE -->
                    <div class="col-span-6 row-span-6 bg-blue-500 p-3.5 flex items-center justify-center border-t-2 border-r-2 border-slate-800 relative">
                        <div class="w-full h-full bg-white rounded-xl shadow-inner p-3 grid grid-cols-2 grid-rows-2 gap-3 items-center justify-items-center">
                            <div class="w-9 h-9 rounded-full bg-blue-200 border-2 border-blue-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-blue-200 border-2 border-blue-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-blue-200 border-2 border-blue-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-blue-200 border-2 border-blue-500 shadow"></div>
                        </div>
                        <div id="base-rank-blue" class="hidden absolute inset-2 z-30 rounded-xl bg-slate-950/75 backdrop-blur-sm flex-col items-center justify-center text-center p-2 pointer-events-none"></div>
                    </div>

                    <!-- Bottom Center: BLUE ARM (Cols 6-8, Rows 9-14) -->
                    <div class="col-span-3 row-span-6 grid grid-cols-3 grid-rows-6 border-t-2 border-slate-800" id="bottom-arm"></div>

                    <!-- Bottom-Right: YELLOW BASE -->
                    <div class="col-span-6 row-span-6 bg-amber-500 p-3.5 flex items-center justify-center border-t-2 border-l-2 border-slate-800 relative">
                        <div class="w-full h-full bg-white rounded-xl shadow-inner p-3 grid grid-cols-2 grid-rows-2 gap-3 items-center justify-items-center">
                            <div class="w-9 h-9 rounded-full bg-amber-200 border-2 border-amber-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-amber-200 border-2 border-amber-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-amber-200 border-2 border-amber-500 shadow"></div>
                            <div class="w-9 h-9 rounded-full bg-amber-200 border-2 border-amber-500 shadow"></div>
                        </div>
                        <div id="base-rank-yellow" class="hidden absolute inset-2 z-30 rounded-xl bg-slate-950/75 backdrop-blur-sm flex-col items-center justify-center text-center p-2 pointer-events-none"></div>
                    </div>
                </div>

                <!-- Cells styling (Arm grids) -->
                <div id="grid-overlay" class="absolute inset-0 pointer-events-none"></div>

                <!-- Token Layer (Interactive Pieces) -->
                <div id="tokens-layer" class="absolute inset-0 z-20 pointer-events-none"></div>

                <!-- Board Toast Overlay (Captures / Bonuses) -->
                <div id="board-toast" class="hidden absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 z-50 bg-slate-900/90 border-2 border-amber-400 text-white font-black text-xs sm:text-sm px-4 py-2 rounded-2xl shadow-2xl pointer-events-none whitespace-nowrap">
                </div>
            </div>
        `;

        this.renderArmCells();
    }

    renderArmCells() {
        const topArm = document.getElementById('top-arm');
        const bottomArm = document.getElementById('bottom-arm');
        const leftArm = document.getElementById('left-arm');
        const rightArm = document.getElementById('right-arm');

        // Top Arm: 6 rows, 3 cols
        let topHtml = '';
        for (let r = 0; r < 6; r++) {
            for (let c = 0; c < 3; c++) {
                const absCol = 6 + c;
                const absRow = r;
                topHtml += this.createCellHtml(absCol, absRow);
            }
        }
        topArm.innerHTML = topHtml;

        // Bottom Arm: 6 rows, 3 cols
        let botHtml = '';
        for (let r = 0; r < 6; r++) {
            for (let c = 0; c < 3; c++) {
                const absCol = 6 + c;
                const absRow = 9 + r;
                botHtml += this.createCellHtml(absCol, absRow);
            }
        }
        bottomArm.innerHTML = botHtml;

        // Left Arm: 3 rows, 6 cols
        let leftHtml = '';
        for (let r = 0; r < 3; r++) {
            for (let c = 0; c < 6; c++) {
                const absCol = c;
                const absRow = 6 + r;
                leftHtml += this.createCellHtml(absCol, absRow);
            }
        }
        leftArm.innerHTML = leftHtml;

        // Right Arm: 3 rows, 6 cols
        let rightHtml = '';
        for (let r = 0; r < 3; r++) {
            for (let c = 0; c < 6; c++) {
                const absCol = 9 + c;
                const absRow = 6 + r;
                rightHtml += this.createCellHtml(absCol, absRow);
            }
        }
        rightArm.innerHTML = rightHtml;
    }

    createCellHtml(col, row) {
        let bg = 'bg-white';
        let content = '';

        // Check Home Lanes
        if (col >= 1 && col <= 5 && row === 7) bg = 'bg-rose-400';
        else if (col === 7 && row >= 1 && row <= 5) bg = 'bg-emerald-400';
        else if (col >= 9 && col <= 13 && row === 7) bg = 'bg-amber-400';
        else if (col === 7 && row >= 9 && row <= 13) bg = 'bg-blue-400';

        // Check Start Cells
        if (col === 1 && row === 6) {
            bg = 'bg-rose-500 text-white';
            content = '<span class="text-[10px] font-black">START</span>';
        } else if (col === 8 && row === 1) {
            bg = 'bg-emerald-500 text-white';
            content = '<span class="text-[10px] font-black">START</span>';
        } else if (col === 13 && row === 8) {
            bg = 'bg-amber-500 text-white';
            content = '<span class="text-[10px] font-black">START</span>';
        } else if (col === 6 && row === 13) {
            bg = 'bg-blue-500 text-white';
            content = '<span class="text-[10px] font-black">START</span>';
        }

        // Check Safe Star Cells
        if ((col === 6 && row === 2) || (col === 12 && row === 6) || (col === 8 && row === 12) || (col === 2 && row === 8)) {
            content = '<span class="text-amber-500 text-base leading-none drop-shadow">⭐</span>';
        }

        return `<div class="${bg} border border-slate-300 flex items-center justify-center font-bold relative">${content}</div>`;
    }

    updateTokens(gameState, currentUserId, autoMoving = false) {
        const tokensLayer = document.getElementById('tokens-layer');
        if (!tokensLayer) return;

        this.updateRankBadges(gameState);

        // Group tokens by cell position to slightly offset if multiple are in same cell
        const cellOccupancy = {};

        gameState.players.forEach(player => {
            const color = player.color;
            player.tokens.forEach(token => {
                const coord = this.getTokenCoordinates(color, token);
                const key = `${coord[0].toFixed(1)}_${coord[1].toFixed(1)}`;
                if (!cellOccupancy[key]) cellOccupancy[key] = [];
                cellOccupancy[key].push({ player, token, color, coord });
            });
        });

        // Determine if it's current user's turn
        const isMyTurn = gameState.currentPlayer.id === currentUserId;
        const validTokens = gameState.validTokens || [];

        let tokensHtml = '';
        Object.keys(cellOccupancy).forEach(key => {
            const list = cellOccupancy[key];
            const count = list.length;

            list.forEach((item, index) => {
                const { player, token, color, coord } = item;
                const tokenId = token.tokenId;
                const isClickable = !autoMoving && isMyTurn && player.id === currentUserId && validTokens.includes(tokenId);

                // Offset slightly within the same cell if multiple tokens share the spot
                let offsetX = 0;
                let offsetY = 0;
                if (count > 1) {
                    const angle = (index / count) * 2 * Math.PI;
                    offsetX = Math.cos(angle) * 0.18;
                    offsetY = Math.sin(angle) * 0.18;
                }

                const leftPercent = ((coord[0] + offsetX) / 15) * 100 + 3.333;
                const topPercent = ((coord[1] + offsetY) / 15) * 100 + 3.333;

                const colorStyles = {
                    red: 'bg-rose-600 border-white ring-rose-300',
                    green: 'bg-emerald-600 border-white ring-emerald-300',
                    yellow: 'bg-amber-500 border-white ring-amber-300',
                    blue: 'bg-blue-600 border-white ring-blue-300'
                };

                const sizeClasses = count > 1
                    ? 'w-5 h-5 sm:w-6 sm:h-6 text-[9px]'
                    : 'w-6 h-6 sm:w-7 sm:h-7 text-[10px]';

                const clickableClasses = isClickable
                    ? 'cursor-pointer pointer-events-auto scale-125 ring-4 animate-bounce z-40'
                    : 'pointer-events-none z-30';

                tokensHtml += `
                    <div id="token-${player.id}-${tokenId}"
                         onclick="window.onLudoTokenClick('${player.id}', ${tokenId})"
                         class="absolute transition-all duration-100 ease-linear -translate-x-1/2 -translate-y-1/2 rounded-full shadow-lg border-2 flex items-center justify-center text-white font-extrabold ${sizeClasses} ${colorStyles[color]} ${clickableClasses}"
                         style="left: ${leftPercent}%; top: ${topPercent}%;">
                         ${tokenId + 1}
                    </div>
                `;
            });
        });

        tokensLayer.innerHTML = tokensHtml;
    }

    getStepCoordinates(color, tokenId, step) {
        if (step === -1) {
            return BOARD_COORDS.bases[color][tokenId];
        }
        if (step >= 56) {
            return BOARD_COORDS.homeCenters[color];
        }
        if (step >= 51) {
            const laneIndex = step - 51;
            return BOARD_COORDS.homeLanes[color][laneIndex] || BOARD_COORDS.homeCenters[color];
        }
        const trackIndex = (START_CELLS[color] + step) % 52;
        return BOARD_COORDS.track[trackIndex] || [0, 0];
    }

    async animateStepByStepMove(playerId, color, tokenId, fromStep, toStep) {
        const tokenEl = document.getElementById(`token-${playerId}-${tokenId}`);
        if (!tokenEl) return;

        tokenEl.classList.add('z-50', 'scale-125', 'ring-4', 'ring-white');

        if (fromStep === -1 && toStep === 0) {
            // Hop out of base to starting cell
            const coord = this.getStepCoordinates(color, tokenId, 0);
            const leftPercent = (coord[0] / 15) * 100 + 3.333;
            const topPercent = (coord[1] / 15) * 100 + 3.333;
            tokenEl.style.left = `${leftPercent}%`;
            tokenEl.style.top = `${topPercent}%`;
            window.soundEngine.playTokenMove();
            await new Promise(r => setTimeout(r, 220));
        } else {
            // Step-by-step hopping animation across cells
            for (let s = fromStep + 1; s <= toStep; s++) {
                const coord = this.getStepCoordinates(color, tokenId, s);
                const leftPercent = (coord[0] / 15) * 100 + 3.333;
                const topPercent = (coord[1] / 15) * 100 + 3.333;
                tokenEl.style.left = `${leftPercent}%`;
                tokenEl.style.top = `${topPercent}%`;
                window.soundEngine.playTokenMove();
                await new Promise(r => setTimeout(r, 145));
            }
        }

        tokenEl.classList.remove('z-50', 'scale-125', 'ring-4', 'ring-white');
    }

    updateRankBadges(gameState) {
        const rankMeta = {
            1: { icon: '👑', label: '1ST', textClass: 'text-amber-300' },
            2: { icon: '🥈', label: '2ND', textClass: 'text-slate-200' },
            3: { icon: '🥉', label: '3RD', textClass: 'text-orange-300' },
            4: { icon: '🏁', label: '4TH', textClass: 'text-slate-400' }
        };

        ['red', 'green', 'yellow', 'blue'].forEach(color => {
            const badgeEl = document.getElementById(`base-rank-${color}`);
            if (!badgeEl) return;
            const player = gameState.players.find(p => p.color === color);
            if (player && player.rank > 0) {
                const meta = rankMeta[player.rank] || rankMeta[4];
                badgeEl.innerHTML = `
                    <div class="text-3xl sm:text-4xl leading-none drop-shadow">${meta.icon}</div>
                    <div class="text-sm sm:text-base font-black ${meta.textClass} mt-1 tracking-wider">${meta.label}</div>
                    ${player.coinsEarned > 0 ? `<div class="text-[10px] font-bold text-emerald-300 mt-0.5">+${player.coinsEarned} 🪙</div>` : ''}
                `;
                badgeEl.classList.remove('hidden');
                badgeEl.classList.add('flex');
            } else {
                badgeEl.classList.add('hidden');
                badgeEl.classList.remove('flex');
            }
        });
    }

    showBoardToast(message) {
        const toast = document.getElementById('board-toast');
        if (!toast) return;
        toast.innerText = message;
        toast.classList.remove('hidden');
        clearTimeout(this._toastTimer);
        this._toastTimer = setTimeout(() => {
            toast.classList.add('hidden');
        }, 1800);
    }

    getTokenCoordinates(color, token) {
        if (token.inBase) {
            return BOARD_COORDS.bases[color][token.tokenId];
        }
        if (token.isHome) {
            return BOARD_COORDS.homeCenters[color];
        }
        if (token.inLane) {
            const laneIndex = token.step - 51;
            return BOARD_COORDS.homeLanes[color][laneIndex] || BOARD_COORDS.homeCenters[color];
        }
        // On track
        return BOARD_COORDS.track[token.trackIndex] || [0, 0];
    }
}

window.LudoBoardRenderer = LudoBoardRenderer;
