import os
import logging
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
import httpx
from pathlib import Path

# Load environment variables
load_dotenv()

# Configuration
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
BACKEND_URL = os.getenv(
    "BACKEND_URL",
    "https://youtubedownloader-production-125c.up.railway.app"
)
MAX_TELEGRAM_UPLOAD_SIZE = int(os.getenv("MAX_TELEGRAM_UPLOAD_SIZE", 50))
# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

class VideoDownloaderBot:
    def __init__(self):
        self.backend_url = BACKEND_URL
        self.session = None

    async def quality_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        # This method is needed for CallbackQueryHandler, just call ask_quality_format
        await self.ask_quality_format(update.callback_query, context)

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /start command"""
        welcome_message = """
🎬 <b>Welcome to Universal Video Downloader Bot!</b>

I can download videos from any social media platform:
• YouTube
• TikTok
• Instagram
• Facebook
• Twitter/X
• Snapchat
• Reddit
• Twitch
• And 1500+ more platforms!

<b>How to use:</b>
1️⃣ Send me any video link
2️⃣ Choose quality (best, high, medium, low)
3️⃣ I'll download and send you the video

/help - Show available commands
/formats - Check available formats for a URL
        """
        await update.message.reply_text(welcome_message, parse_mode='HTML')
    
    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /help command"""
        help_text = """
<b>Available Commands:</b>

/start - Start the bot
/help - Show this message
/formats - Get formats for a URL (usage: /formats &lt;url&gt;)

<b>How to download:</b>
Simply send me a video URL and choose your preferred quality!

<b>Supported Qualities:</b>
• <b>best</b> - Highest quality available
• <b>high</b> - High resolution (≤1080p)
• <b>medium</b> - Medium resolution (≤720p)
• <b>low</b> - Low resolution (≤360p)
        """
        await update.message.reply_text(help_text, parse_mode='HTML')
    
    import uuid
    async def handle_url(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle video URL messages"""
        url = update.message.text.strip()
        # Check if it's a valid URL
        if not (url.startswith('http://') or url.startswith('https://')):
            await update.message.reply_text("❌ Please send a valid URL starting with http:// or https://")
            return
        # Generate a short unique key for this URL
        url_key = str(self.uuid.uuid4())[:8]
        if 'url_map' not in context.user_data:
            context.user_data['url_map'] = {}
        context.user_data['url_map'][url_key] = url
        context.user_data['pending_url_key'] = url_key
        # Immediately show quality/format options
        keyboard = [
            [InlineKeyboardButton("🎬 Best (Video)", callback_data=f"download_best_video_{url_key}"),
             InlineKeyboardButton("📺 High (Video)", callback_data=f"download_high_video_{url_key}")],
            [InlineKeyboardButton("📱 Medium (Video)", callback_data=f"download_medium_video_{url_key}"),
             InlineKeyboardButton("⚡ Low (Video)", callback_data=f"download_low_video_{url_key}")],
            [InlineKeyboardButton("🎵 Best (MP3)", callback_data=f"download_best_mp3_{url_key}")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await update.message.reply_text("🎯 Please select quality and format:", reply_markup=reply_markup)
    
    # Remove cookie_callback and related logic

    # Remove ask_quality_format, now handled in handle_url

    async def handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await self.handle_url(update, context)

    async def quality_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        # Parse callback data: download_<quality>_<type>_<urlkey>
        data_parts = query.data.split('download_')[1].split('_')
        quality = data_parts[0]
        file_type = data_parts[1]
        url_key = '_'.join(data_parts[2:])
        url = context.user_data.get('url_map', {}).get(url_key)
        if not url:
            await query.message.reply_text("❌ Error: Could not find the original URL. Please try again.")
            return
        await query.edit_message_text(f"⏳ Downloading {file_type.upper()} with {quality} quality...\nThis may take a moment...")
        try:
            async with httpx.AsyncClient(timeout=600) as client:
                url_backend = f"{self.backend_url}/download"
                cookies = context.user_data.get('cookies')
                req_json = {"url": url, "quality": quality, "type": file_type}
                if cookies:
                    req_json["cookies"] = cookies
                async with client.stream("POST", url_backend, json=req_json) as response:
                    if response.status_code == 200:
                        # Save the file temporarily
                        content_disp = response.headers.get("content-disposition", "")
                        filename = "media_download"
                        if "filename=" in content_disp:
                            filename = content_disp.split("filename=")[-1].strip().strip('"')
                        temp_path = os.path.join("downloads", filename)
                        os.makedirs("downloads", exist_ok=True)
                        with open(temp_path, "wb") as f:
                            async for chunk in response.aiter_bytes():
                                f.write(chunk)
                        file_size_mb = os.path.getsize(temp_path) / (1024 * 1024)
                        info_text = f"<b>Download Complete!</b>\n🎯 <b>Quality:</b> {quality}\n🎵 <b>Type:</b> {file_type.upper()}"
                        if file_size_mb > MAX_TELEGRAM_UPLOAD_SIZE:
                            await query.message.reply_text(
                                f"⚠️ File is too large ({file_size_mb:.2f} MB) for Telegram Bot API. "
                                f"Maximum allowed is {MAX_TELEGRAM_UPLOAD_SIZE} MB."
                            )
                            os.remove(temp_path)
                            return
                        try:
                            with open(temp_path, 'rb') as media_file:
                                if file_type == 'mp3':
                                    await query.message.reply_audio(
                                        audio=media_file,
                                        caption=info_text,
                                        parse_mode='HTML',
                                        read_timeout=300,
                                        write_timeout=300,
                                        pool_timeout=300
                                    )
                                else:
                                    await query.message.reply_video(
                                        video=media_file,
                                        caption=info_text,
                                        parse_mode='HTML',
                                        read_timeout=300,
                                        write_timeout=300,
                                        pool_timeout=300
                                    )
                        except Exception as e:
                            logger.error(f"Error sending file to Telegram: {e}")
                            try:
                                with open(temp_path, 'rb') as media_file:
                                    await query.message.reply_document(
                                        document=media_file,
                                        caption=info_text,
                                        parse_mode='HTML',
                                        read_timeout=300,
                                        write_timeout=300,
                                        pool_timeout=300
                                    )
                            except Exception as e_fallback:
                                logger.error(f"Fallback sending also failed: {e_fallback}")
                                await query.message.reply_text("⚠️ There was an error uploading the file to Telegram.")
                        finally:
                            if os.path.exists(temp_path):
                                os.remove(temp_path)
                    else:
                        try:
                            error = (await response.aread()).decode()
                        except Exception:
                            error = response.reason_phrase
                        await query.message.reply_text(f"❌ Error: {error}")
        except Exception as e:
            logger.error(f"Download error: {str(e)}")
            await query.message.reply_text(f"❌ Error downloading file: {str(e)}")
    
    async def formats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle /formats command"""
        if not context.args:
            await update.message.reply_text("Usage: /formats <url>")
            return
        
        url = context.args[0]
        await update.message.reply_text("⏳ Fetching available formats...")
        
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get(f"{self.backend_url}/formats/{url}")
                
                if response.status_code == 200:
                    result = response.json()
                    title = result.get('title', 'Unknown')
                    formats = result.get('formats', [])
                    
                    format_text = f"<b>Available Formats for: {title}</b>\n\n"
                    for fmt in formats[:10]:  # Show top 10 formats
                        format_text += f"• {fmt.get('resolution')} ({fmt.get('ext')})\n"
                    
                    await update.message.reply_text(format_text, parse_mode='HTML')
                else:
                    error = response.json().get('detail', 'Unknown error')
                    await update.message.reply_text(f"❌ Error: {error}")
        
        except Exception as e:
            logger.error(f"Format fetch error: {str(e)}")
            await update.message.reply_text(f"❌ Error fetching formats: {str(e)}")

async def main():
    """Start the bot"""
    if not TELEGRAM_BOT_TOKEN:
        logger.error("❌ TELEGRAM_BOT_TOKEN not found in .env file!")
        raise ValueError("TELEGRAM_BOT_TOKEN is required in .env file")
    
    logger.info("🤖 Starting Universal Video Downloader Bot...")
    
    bot = VideoDownloaderBot()
    
    # Create the Application
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    
    # Add handlers
    app.add_handler(CommandHandler("start", bot.start_command))
    app.add_handler(CommandHandler("help", bot.help_command))
    app.add_handler(CommandHandler("formats", bot.formats_command))
    app.add_handler(CallbackQueryHandler(bot.quality_callback, pattern="^download_"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.handle_text))
    
    # Start the bot
    logger.info("✅ Bot is running! Press Ctrl+C to stop.")
    await app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    import os
    import logging
    from telegram.ext import Application, CommandHandler, MessageHandler, filters, CallbackQueryHandler
    from telegram import Update

    # Load environment variables
    from dotenv import load_dotenv
    load_dotenv()

    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    if not TELEGRAM_BOT_TOKEN:
        raise ValueError("TELEGRAM_BOT_TOKEN is required in .env file")

    from telegram_bot import VideoDownloaderBot
    bot = VideoDownloaderBot()
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", bot.start_command))
    app.add_handler(CommandHandler("help", bot.help_command))
    app.add_handler(CommandHandler("formats", bot.formats_command))
    app.add_handler(CallbackQueryHandler(bot.quality_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.handle_url))
    logging.info("✅ Bot is running! Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)
