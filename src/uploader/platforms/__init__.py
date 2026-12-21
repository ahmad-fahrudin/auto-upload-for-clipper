"""Platform uploader registry."""

from uploader.platforms.base import BaseUploader
from uploader.platforms.facebook_reels import FacebookReelsUploader
from uploader.platforms.instagram_mbs import InstagramMBSUploader
from uploader.platforms.tiktok import TikTokUploader
from uploader.platforms.youtube import YouTubeUploader

UPLOADERS: dict[str, BaseUploader] = {
    "youtube": YouTubeUploader(),
    "tiktok": TikTokUploader(),
    "instagram": InstagramMBSUploader(),
    "facebook": FacebookReelsUploader(),
}

__all__ = ["UPLOADERS", "BaseUploader"]
