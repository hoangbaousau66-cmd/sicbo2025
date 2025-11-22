import os
import json
import logging
import asyncio
import random
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from enum import Enum

import sqlite3
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes

# Cấu hình
BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"
ADMIN_USER_ID = 123456789  # Thay bằng ID Telegram của admin
MIN_WITHDRAW = 200
BET_AMOUNTS = [5, 10, 20, 50, 100, 200, 500]
DATABASE_FILE = "sicbo_game.db"

# Thiết lập logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Khởi tạo database
def init_database():
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    
    # Bảng người chơi
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS players (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            balance INTEGER DEFAULT 0,
            total_deposit INTEGER DEFAULT 0,
            total_withdraw INTEGER DEFAULT 0,
            total_bet INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Bảng lịch sử giao dịch
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            type TEXT, -- 'deposit', 'withdraw', 'bet', 'win'
            amount INTEGER,
            status TEXT DEFAULT 'pending', -- 'pending', 'completed', 'rejected'
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Bảng lịch sử game
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS game_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            result TEXT, -- 'tai', 'xiu'
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Bảng cược
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS bets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            round_id INTEGER,
            bet_type TEXT, -- 'tai', 'xiu'
            amount INTEGER,
            result TEXT, -- 'win', 'lose'
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Bảng mã khuyến mãi
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promo_codes (
            code TEXT PRIMARY KEY,
            amount INTEGER,
            used_count INTEGER DEFAULT 0,
            max_uses INTEGER DEFAULT 1,
            expires_at TIMESTAMP
        )
    ''')
    
    # Bảng sử dụng mã khuyến mãi
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS promo_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            code TEXT,
            used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    conn.commit()
    conn.close()

# Lớp quản lý game
class SicBoGame:
    def __init__(self):
        self.current_round = None
        self.betting_open = False
        self.round_start_time = None
        self.round_duration = 60  # 60 giây
        self.bets = {}
        self.last_results = []
        
    def start_new_round(self):
        self.current_round = int(time.time())
        self.betting_open = True
        self.round_start_time = time.time()
        self.bets = {}
        return self.current_round
    
    def place_bet(self, user_id: int, bet_type: str, amount: int):
        if not self.betting_open:
            return False, "Thời gian đặt cược đã kết thúc!"
        
        if user_id in self.bets:
            return False, "Bạn đã đặt cược cho ván này!"
        
        self.bets[user_id] = {
            'type': bet_type,
            'amount': amount,
            'timestamp': time.time()
        }
        return True, "Đặt cược thành công!"
    
    def get_remaining_time(self):
        if not self.round_start_time:
            return 0
        elapsed = time.time() - self.round_start_time
        remaining = max(0, self.round_duration - elapsed)
        return int(remaining)
    
    def calculate_result(self):
        # Logic kết quả với độ khó đoán cao
        # Tỉ lệ thắng ngẫu nhiên nhưng khó đoán
        rand_val = random.random()
        
        # Tăng độ khó đoán bằng cách sử dụng nhiều yếu tố
        timestamp_factor = int(time.time()) % 100 / 100
        total_bets_tai = sum(bet['amount'] for bet in self.bets.values() if bet['type'] == 'tai')
        total_bets_xiu = sum(bet['amount'] for bet in self.bets.values() if bet['type'] == 'xiu')
        
        # Tính toán kết quả dựa trên nhiều yếu tố
        if total_bets_tai + total_bets_xiu > 0:
            bet_ratio = total_bets_tai / (total_bets_tai + total_bets_xiu)
            combined_factor = (rand_val * 0.6 + timestamp_factor * 0.2 + bet_ratio * 0.2)
        else:
            combined_factor = (rand_val * 0.8 + timestamp_factor * 0.2)
        
        result = 'tai' if combined_factor > 0.5 else 'xiu'
        
        # Lưu kết quả
        self.last_results.append(result)
        if len(self.last_results) > 10:
            self.last_results.pop(0)
        
        # Lưu vào database
        conn = sqlite3.connect(DATABASE_FILE)
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO game_history (result) VALUES (?)",
            (result,)
        )
        conn.commit()
        conn.close()
        
        return result
    
    def process_all_in_bets(self, result):
        # Xử lý all-in: người chơi all-in sẽ thua nếu kết quả ngược lại
        for user_id, bet in self.bets.items():
            conn = sqlite3.connect(DATABASE_FILE)
            cursor = conn.cursor()
            
            # Kiểm tra xem có phải all-in không
            cursor.execute("SELECT balance FROM players WHERE user_id = ?", (user_id,))
            player_data = cursor.fetchone()
            
            if player_data and bet['amount'] >= player_data[0]:
                # Đây là all-in, đảo ngược kết quả
                actual_result = 'xiu' if result == 'tai' else 'tai'
            else:
                actual_result = result
            
            # Xác định thắng/thua
            win = bet['type'] == actual_result
            
            # Cập nhật số dư
            if win:
                new_balance = player_data[0] + bet['amount']
                cursor.execute(
                    "UPDATE players SET balance = ?, total_bet = total_bet + ? WHERE user_id = ?",
                    (new_balance, bet['amount'], user_id)
                )
                # Ghi lịch sử thắng
                cursor.execute(
                    "INSERT INTO transactions (user_id, type, amount, status, details) VALUES (?, 'win', ?, 'completed', ?)",
                    (user_id, bet['amount'], f"Thắng cược {bet['type']}")
                )
            else:
                new_balance = player_data[0] - bet['amount']
                cursor.execute(
                    "UPDATE players SET balance = ?, total_bet = total_bet + ? WHERE user_id = ?",
                    (new_balance, bet['amount'], user_id)
                )
            
            # Lưu lịch sử cược
            cursor.execute(
                "INSERT INTO bets (user_id, round_id, bet_type, amount, result) VALUES (?, ?, ?, ?, ?)",
                (user_id, self.current_round, bet['type'], bet['amount'], 'win' if win else 'lose')
            )
            
            conn.commit()
            conn.close()
        
        self.betting_open = False

# Khởi tạo game
game = SicBoGame()

# Hàm tiện ích database
def get_player_data(user_id: int):
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM players WHERE user_id = ?", (user_id,))
    player = cursor.fetchone()
    conn.close()
    
    if player:
        return {
            'user_id': player[0],
            'username': player[1],
            'first_name': player[2],
            'balance': player[3],
            'total_deposit': player[4],
            'total_withdraw': player[5],
            'total_bet': player[6],
            'created_at': player[7]
        }
    return None

def create_player(user_id: int, username: str, first_name: str):
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR IGNORE INTO players (user_id, username, first_name) VALUES (?, ?, ?)",
        (user_id, username, first_name)
    )
    conn.commit()
    conn.close()

def update_balance(user_id: int, amount: int):
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE players SET balance = balance + ? WHERE user_id = ?",
        (amount, user_id)
    )
    conn.commit()
    conn.close()

# Hàm xử lý bot
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    create_player(user.id, user.username, user.first_name)
    
    keyboard = [
        [InlineKeyboardButton("🎮 Chơi Game", callback_data="play_game")],
        [InlineKeyboardButton("💰 Nạp Tiền", callback_data="deposit"),
         InlineKeyboardButton("💳 Rút Tiền", callback_data="withdraw")],
        [InlineKeyboardButton("📊 Xem Số Dư", callback_data="check_balance"),
         InlineKeyboardButton("🏆 Bảng Xếp Hạng", callback_data="leaderboard")],
        [InlineKeyboardButton("📋 Lịch Sử", callback_data="history"),
         InlineKeyboardButton("🎁 Mã Khuyến Mãi", callback_data="promo_code")]
    ]
    
    if user.id == ADMIN_USER_ID:
        keyboard.append([InlineKeyboardButton("👑 Admin Panel", callback_data="admin_panel")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"Chào mừng {user.first_name} đến với game Tài Xỉu Sic Bo!\n\n"
        "Hãy chọn một tùy chọn từ menu bên dưới:",
        reply_markup=reply_markup
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    user_id = query.from_user.id
    data = query.data
    
    if data == "play_game":
        await show_game_interface(query, context)
    elif data == "deposit":
        await show_deposit_info(query, context)
    elif data == "withdraw":
        await request_withdraw_info(query, context)
    elif data == "check_balance":
        await show_balance(query, context)
    elif data == "leaderboard":
        await show_leaderboard(query, context)
    elif data == "history":
        await show_history(query, context)
    elif data == "promo_code":
        await request_promo_code(query, context)
    elif data == "admin_panel":
        if user_id == ADMIN_USER_ID:
            await show_admin_panel(query, context)
    elif data.startswith("bet_"):
        await handle_bet(query, context)
    elif data.startswith("allin_"):
        await handle_all_in(query, context)

async def show_game_interface(update, context):
    if isinstance(update, Update):
        query = update.callback_query
    else:
        query = update
    
    # Hiển thị kết quả gần đây
    recent_results = ""
    for result in game.last_results:
        icon = "⚫" if result == "tai" else "⚪"
        recent_results += icon
    
    # Hiển thị thời gian còn lại
    remaining_time = game.get_remaining_time()
    
    # Nút cược
    bet_buttons = []
    for amount in BET_AMOUNTS:
        bet_buttons.append([
            InlineKeyboardButton(f"Tài {amount}K", callback_data=f"bet_tai_{amount}"),
            InlineKeyboardButton(f"Xỉu {amount}K", callback_data=f"bet_xiu_{amount}")
        ])
    
    # Nút all-in
    bet_buttons.append([
        InlineKeyboardButton("🔥 ALL IN TÀI", callback_data="allin_tai"),
        InlineKeyboardButton("🔥 ALL IN XỈU", callback_data="allin_xiu")
    ])
    
    # Menu
    bet_buttons.append([
        InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")
    ])
    
    reply_markup = InlineKeyboardMarkup(bet_buttons)
    
    message_text = (
        f"🎲 **GAME TÀI XỈU SIC BO** 🎲\n\n"
        f"Kết quả gần đây: {recent_results}\n"
        f"Thời gian còn lại: {remaining_time} giây\n\n"
        f"Chọn cược của bạn:"
    )
    
    await query.edit_message_text(
        message_text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def handle_bet(update, context):
    query = update.callback_query
    user_id = query.from_user.id
    
    # Lấy thông tin cược
    _, bet_type, amount_str = query.data.split("_")
    amount = int(amount_str)
    
    # Kiểm tra số dư
    player_data = get_player_data(user_id)
    if not player_data or player_data['balance'] < amount:
        await query.answer("Số dư không đủ!", show_alert=True)
        return
    
    # Đặt cược
    success, message = game.place_bet(user_id, bet_type, amount)
    
    if success:
        # Trừ tiền
        update_balance(user_id, -amount)
        
        # Thông báo thành công
        bet_type_text = "TÀI" if bet_type == "tai" else "XỈU"
        await query.answer(f"Đã đặt cược {amount}K vào {bet_type_text}!")
        
        # Cập nhật giao diện
        await show_game_interface(update, context)
    else:
        await query.answer(message, show_alert=True)

async def handle_all_in(update, context):
    query = update.callback_query
    user_id = query.from_user.id
    
    # Lấy thông tin all-in
    _, bet_type = query.data.split("_")
    
    # Kiểm tra số dư
    player_data = get_player_data(user_id)
    if not player_data or player_data['balance'] <= 0:
        await query.answer("Số dư không đủ để all-in!", show_alert=True)
        return
    
    # Đặt cược all-in
    amount = player_data['balance']
    success, message = game.place_bet(user_id, bet_type, amount)
    
    if success:
        # Trừ tiền
        update_balance(user_id, -amount)
        
        # Thông báo thành công
        bet_type_text = "TÀI" if bet_type == "tai" else "XỈU"
        await query.answer(f"Đã ALL IN {amount}K vào {bet_type_text}!")
        
        # Cập nhật giao diện
        await show_game_interface(update, context)
    else:
        await query.answer(message, show_alert=True)

async def show_deposit_info(update, context):
    if isinstance(update, Update):
        query = update.callback_query
    else:
        query = update
    
    # Thông tin nạp tiền (thay bằng thông tin thực tế)
    deposit_info = (
        "💰 **THÔNG TIN NẠP TIỀN** 💰\n\n"
        "Để nạp tiền, vui lòng chuyển khoản đến:\n"
        "📌 **Số tài khoản: 123456789**\n"
        "📌 **Ngân hàng: Vietcombank**\n"
        "📌 **Chủ tài khoản: NGUYEN VAN A**\n\n"
        "Sau khi chuyển khoản, tiền sẽ được cộng tự động vào tài khoản của bạn trong vòng 1-5 phút.\n\n"
        "Lưu ý: Ghi nội dung chuyển khoản theo cú pháp: NAP_[ID Telegram của bạn]"
    )
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        deposit_info,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def request_withdraw_info(update, context):
    query = update.callback_query
    
    context.user_data['awaiting_withdraw'] = True
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        "💳 **RÚT TIỀN** 💳\n\n"
        f"Rút tối thiểu: {MIN_WITHDRAW}K\n\n"
        "Vui lòng nhập thông tin rút tiền theo định dạng:\n"
        "`Tên chủ tài khoản | Số tài khoản | Ngân hàng | Số tiền`\n\n"
        "Ví dụ: `NGUYEN VAN A | 123456789 | Vietcombank | 200`",
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def show_balance(update, context):
    if isinstance(update, Update):
        query = update.callback_query
    else:
        query = update
    
    user_id = query.from_user.id
    player_data = get_player_data(user_id)
    
    if player_data:
        balance_text = (
            f"💰 **SỐ DƯ TÀI KHOẢN** 💰\n\n"
            f"👤 Tên: {player_data['first_name']}\n"
            f"💵 Số dư: {player_data['balance']}K\n"
            f"📥 Tổng nạp: {player_data['total_deposit']}K\n"
            f"📤 Tổng rút: {player_data['total_withdraw']}K\n"
            f"🎯 Tổng cược: {player_data['total_bet']}K"
        )
    else:
        balance_text = "Không tìm thấy thông tin tài khoản!"
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        balance_text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def show_leaderboard(update, context):
    if isinstance(update, Update):
        query = update.callback_query
    else:
        query = update
    
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT first_name, total_bet, balance FROM players ORDER BY total_bet DESC LIMIT 10"
    )
    top_players = cursor.fetchall()
    conn.close()
    
    leaderboard_text = "🏆 **BẢNG XẾP HẠNG** 🏆\n\n"
    
    for i, (name, total_bet, balance) in enumerate(top_players, 1):
        medal = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
        leaderboard_text += f"{medal} {name} - Cược: {total_bet}K - Dư: {balance}K\n"
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        leaderboard_text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def show_history(update, context):
    if isinstance(update, Update):
        query = update.callback_query
    else:
        query = update
    
    user_id = query.from_user.id
    
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT type, amount, created_at FROM transactions WHERE user_id = ? ORDER BY created_at DESC LIMIT 10",
        (user_id,)
    )
    transactions = cursor.fetchall()
    
    cursor.execute(
        "SELECT bet_type, amount, result, created_at FROM bets WHERE user_id = ? ORDER BY created_at DESC LIMIT 10",
        (user_id,)
    )
    bets = cursor.fetchall()
    conn.close()
    
    history_text = "📋 **LỊCH SỬ GIAO DỊCH** 📋\n\n"
    
    history_text += "💳 **Giao dịch:**\n"
    for trans_type, amount, created_at in transactions:
        icon = "📥" if trans_type == "deposit" else "📤" if trans_type == "withdraw" else "🎯" if trans_type == "bet" else "💰"
        history_text += f"{icon} {trans_type.upper()}: {amount}K - {created_at[:16]}\n"
    
    history_text += "\n🎲 **Lịch sử cược:**\n"
    for bet_type, amount, result, created_at in bets:
        result_icon = "✅" if result == "win" else "❌"
        history_text += f"{result_icon} {bet_type.upper()}: {amount}K - {created_at[:16]}\n"
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        history_text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def request_promo_code(update, context):
    query = update.callback_query
    
    context.user_data['awaiting_promo'] = True
    
    keyboard = [[InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        "🎁 **MÃ KHUYẾN MÃI** 🎁\n\n"
        "Nhập mã khuyến mãi của bạn:",
        reply_markup=reply_markup
    )

async def show_admin_panel(update, context):
    query = update.callback_query
    
    # Thống kê
    conn = sqlite3.connect(DATABASE_FILE)
    cursor = conn.cursor()
    
    cursor.execute("SELECT COUNT(*) FROM players")
    total_players = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM game_history")
    total_games = cursor.fetchone()[0]
    
    cursor.execute("SELECT SUM(amount) FROM transactions WHERE type = 'deposit' AND status = 'completed'")
    total_deposit = cursor.fetchone()[0] or 0
    
    cursor.execute("SELECT SUM(amount) FROM transactions WHERE type = 'withdraw' AND status = 'pending'")
    pending_withdrawals = cursor.fetchone()[0] or 0
    
    conn.close()
    
    admin_text = (
        "👑 **ADMIN PANEL** 👑\n\n"
        f"👥 Tổng người chơi: {total_players}\n"
        f"🎲 Tổng số game: {total_games}\n"
        f"💰 Tổng nạp: {total_deposit}K\n"
        f"⏳ Rút đang chờ: {pending_withdrawals}K\n\n"
        "Chức năng admin:"
    )
    
    keyboard = [
        [InlineKeyboardButton("🔄 Chỉnh Kết Quả Game", callback_data="admin_change_result")],
        [InlineKeyboardButton("📊 Xem Tất Cả Người Chơi", callback_data="admin_view_players")],
        [InlineKeyboardButton("✅ Duyệt Rút Tiền", callback_data="admin_approve_withdraw")],
        [InlineKeyboardButton("🔙 Quay Lại", callback_data="main_menu")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await query.edit_message_text(
        admin_text,
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    message_text = update.message.text
    
    # Xử lý thông tin rút tiền
    if context.user_data.get('awaiting_withdraw'):
        try:
            parts = [part.strip() for part in message_text.split('|')]
            if len(parts) == 4:
                name, account, bank, amount = parts
                amount = int(amount)
                
                if amount < MIN_WITHDRAW:
                    await update.message.reply_text(f"Số tiền rút tối thiểu là {MIN_WITHDRAW}K!")
                    return
                
                player_data = get_player_data(user_id)
                if not player_data or player_data['balance'] < amount:
                    await update.message.reply_text("Số dư không đủ!")
                    return
                
                # Tạo yêu cầu rút tiền
                conn = sqlite3.connect(DATABASE_FILE)
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO transactions (user_id, type, amount, status, details) VALUES (?, 'withdraw', ?, 'pending', ?)",
                    (user_id, amount, f"{name}|{account}|{bank}")
                )
                conn.commit()
                conn.close()
                
                await update.message.reply_text(
                    f"✅ Đã gửi yêu cầu rút {amount}K!\n"
                    f"Thông tin: {name} - {account} - {bank}\n"
                    f"Yêu cầu của bạn sẽ được xử lý trong vòng 24h."
                )
                
                # Thông báo cho admin
                if ADMIN_USER_ID:
                    await context.bot.send_message(
                        ADMIN_USER_ID,
                        f"🆘 YÊU CẦU RÚT TIỀN MỚI:\n"
                        f"User: {player_data['first_name']} (@{player_data['username']})\n"
                        f"Số tiền: {amount}K\n"
                        f"Thông tin: {name} - {account} - {bank}"
                    )
                
            else:
                await update.message.reply_text("Định dạng không đúng! Vui lòng nhập theo định dạng: Tên | Số TK | Ngân hàng | Số tiền")
        except ValueError:
            await update.message.reply_text("Số tiền không hợp lệ!")
        
        context.user_data['awaiting_withdraw'] = False
    
    # Xử lý mã khuyến mãi
    elif context.user_data.get('awaiting_promo'):
        code = message_text.upper().strip()
        
        conn = sqlite3.connect(DATABASE_FILE)
        cursor = conn.cursor()
        
        # Kiểm tra mã
        cursor.execute(
            "SELECT amount, used_count, max_uses, expires_at FROM promo_codes WHERE code = ?",
            (code,)
        )
        promo_data = cursor.fetchone()
        
        if not promo_data:
            await update.message.reply_text("Mã khuyến mãi không tồn tại!")
        else:
            amount, used_count, max_uses, expires_at = promo_data
            
            # Kiểm tra đã sử dụng chưa
            cursor.execute(
                "SELECT * FROM promo_usage WHERE user_id = ? AND code = ?",
                (user_id, code)
            )
            if cursor.fetchone():
                await update.message.reply_text("Bạn đã sử dụng mã này rồi!")
            elif used_count >= max_uses:
                await update.message.reply_text("Mã khuyến mãi đã hết lượt sử dụng!")
            elif expires_at and datetime.now() > datetime.fromisoformat(expires_at):
                await update.message.reply_text("Mã khuyến mãi đã hết hạn!")
            else:
                # Áp dụng mã
                update_balance(user_id, amount)
                cursor.execute(
                    "UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?",
                    (code,)
                )
                cursor.execute(
                    "INSERT INTO promo_usage (user_id, code) VALUES (?, ?)",
                    (user_id, code)
                )
                cursor.execute(
                    "INSERT INTO transactions (user_id, type, amount, status, details) VALUES (?, 'deposit', ?, 'completed', ?)",
                    (user_id, amount, f"Promo code: {code}")
                )
                conn.commit()
                
                await update.message.reply_text(f"✅ Đã áp dụng mã khuyến mãi! Nhận được {amount}K!")
        
        conn.close()
        context.user_data['awaiting_promo'] = False

# Hàm xử lý game loop
async def game_loop(context: ContextTypes.DEFAULT_TYPE):
    if not game.betting_open:
        # Bắt đầu ván mới
        round_id = game.start_new_round()
        logger.info(f"Bắt đầu ván mới: {round_id}")
        
        # Thông báo cho tất cả người chơi
        # Ở đây có thể thêm code để thông báo đến tất cả người chơi đang active
    else:
        # Kiểm tra nếu hết thời gian cược
        if game.get_remaining_time() == 0:
            # Tính kết quả
            result = game.calculate_result()
            logger.info(f"Kết quả ván: {result}")
            
            # Xử lý cược
            game.process_all_in_bets(result)
            
            # Thông báo kết quả
            # Ở đây có thể thêm code để thông báo kết quả đến người chơi

# Hàm main
def main():
    # Khởi tạo database
    init_database()
    
    # Tạo application
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Thêm handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    # Thêm job cho game loop (chạy mỗi 10 giây)
    application.job_queue.run_repeating(game_loop, interval=10, first=10)
    
    # Bắt đầu bot
    application.run_polling()

if __name__ == "__main__":
    main()