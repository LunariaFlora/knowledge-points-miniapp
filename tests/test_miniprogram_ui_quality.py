import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MINIPROGRAM = ROOT / "微信小程序"


class MiniProgramUiQualityTests(unittest.TestCase):
    def test_project_stays_below_wechat_quality_thresholds(self) -> None:
        files = [path for path in MINIPROGRAM.rglob("*") if path.is_file()]
        media_extensions = {
            ".aac",
            ".flac",
            ".gif",
            ".jpeg",
            ".jpg",
            ".m4a",
            ".mp3",
            ".ogg",
            ".png",
            ".svg",
            ".wav",
            ".webp",
        }
        media_files = [path for path in files if path.suffix.lower() in media_extensions]
        oversized = [
            f"{path.relative_to(MINIPROGRAM)} ({path.stat().st_size} bytes)"
            for path in files
            if path.stat().st_size > 200 * 1024
        ]
        self.assertEqual(oversized, [], f"Files exceed 200 KB: {oversized}")
        self.assertLessEqual(
            sum(path.stat().st_size for path in media_files),
            80 * 1024,
            "Local mini-program media exceeds the 80 KB project budget; use HTTPS assets for nonessential artwork",
        )
        self.assertLess(
            sum(path.stat().st_size for path in files),
            int(1.5 * 1024 * 1024),
            "Mini-program source directory exceeds the 1.5 MB quality target",
        )

    def test_pack_ignore_only_mentions_existing_paths(self) -> None:
        config = json.loads((MINIPROGRAM / "project.config.json").read_text(encoding="utf-8"))
        missing = []
        for item in config["packOptions"]["ignore"]:
            target = MINIPROGRAM / item["value"]
            if not target.exists():
                missing.append(item["value"])
        self.assertEqual(missing, [])

    def test_every_modal_close_uses_the_shared_centered_visual(self) -> None:
        modal_files = [
            MINIPROGRAM / "pages/home/home.wxml",
            MINIPROGRAM / "pages/exchange/exchange.wxml",
            MINIPROGRAM / "pages/profile/profile.wxml",
            MINIPROGRAM / "pages/records/records.wxml",
            MINIPROGRAM / "pages/invite/invite.wxml",
            MINIPROGRAM / "pages/gift-detail/gift-detail.wxml",
        ]
        for path in modal_files:
            source = path.read_text(encoding="utf-8")
            for line in (line for line in source.splitlines() if 'class="modal-close"' in line):
                self.assertIn('hover-class="modal-close-pressed"', line, path.name)
                self.assertIn('class="modal-close-visual"', line, path.name)

        styles = (MINIPROGRAM / "app.wxss").read_text(encoding="utf-8")
        self.assertIn("width: 88rpx !important", styles)
        self.assertIn("left: 50%", styles)
        self.assertIn("top: 50%", styles)
        self.assertIn("translate(-50%, -50%)", styles)

    def test_poster_is_server_composed_and_uses_real_wechat_share_actions(self) -> None:
        markup = (MINIPROGRAM / "pages/invite/invite.wxml").read_text(encoding="utf-8")
        script = (MINIPROGRAM / "pages/invite/invite.js").read_text(encoding="utf-8")
        self.assertEqual(markup.count('mode="aspectFit"'), 2)
        self.assertNotIn('mode="widthFix"', markup)
        self.assertNotIn("<canvas", markup)
        self.assertNotIn("createCanvasContext", script)
        self.assertNotIn("canvasToTempFilePath", script)
        self.assertIn("/api/invitations/poster?templateId=", script)
        self.assertIn("wx.showShareImageMenu", script)
        self.assertIn("wx.saveImageToPhotosAlbum", script)
        self.assertIn('share.build({ title: this.data.shareTitle })', script)
        self.assertNotIn('/assets/invite-share-card.jpg', script)

    def test_user_pages_share_with_the_same_invitation_payload(self) -> None:
        helper = (MINIPROGRAM / "utils" / "share.js").read_text(encoding="utf-8")
        self.assertIn('/media/defaults/mobile-invite-share-card-v2.jpg', helper)
        self.assertIn('inviteCode=', helper)
        self.assertIn('inviteSource=SHARE_CARD', helper)
        self.assertIn('promise: api.snapshot()', helper)

        pages = (
            "home",
            "exchange",
            "gift-detail",
            "profile",
            "videos",
            "player",
            "points",
            "records",
            "invite",
            "settings",
            "rules",
        )
        for page in pages:
            source = (MINIPROGRAM / "pages" / page / f"{page}.js").read_text(encoding="utf-8")
            self.assertIn('require("../../utils/share")', source, page)
            self.assertIn("share.enableMenu()", source, page)
            self.assertIn("onShareAppMessage()", source, page)

    def test_large_home_and_share_artwork_is_not_bundled(self) -> None:
        home_script = (MINIPROGRAM / "pages" / "home" / "home.js").read_text(encoding="utf-8")
        home_markup = (MINIPROGRAM / "pages" / "home" / "home.wxml").read_text(encoding="utf-8")
        self.assertFalse((MINIPROGRAM / "assets" / "home-banner-reference.jpg").exists())
        self.assertFalse((MINIPROGRAM / "assets" / "invite-share-card.jpg").exists())
        self.assertIn("/media/defaults/mobile-home-banner-reference.jpg", home_script)
        self.assertNotIn("health-banner-generated", home_markup)
        self.assertIn('mode="widthFix"', home_markup)

    def test_test_only_explanations_are_not_rendered(self) -> None:
        rendered_sources = "\n".join(
            path.read_text(encoding="utf-8") for path in MINIPROGRAM.rglob("*.wxml")
        )
        for phrase in (
            "不提供邮寄或物流服务",
            "地址已记录，暂未提供地图定位",
            "请到店后向工作人员出示二维码",
        ):
            self.assertNotIn(phrase, rendered_sources)

        records_js = (MINIPROGRAM / "pages" / "records" / "records.js").read_text(
            encoding="utf-8"
        )
        records_wxml = (MINIPROGRAM / "pages" / "records" / "records.wxml").read_text(
            encoding="utf-8"
        )
        self.assertIn("displayGiftName: cleanTestLabel", records_js)
        self.assertIn("displayStoreName: cleanTestLabel", records_js)
        self.assertIn("displayStoreAddress: hasMapLocation ?", records_js)
        self.assertNotIn("门店地址暂未填写", records_wxml)

    def test_profile_completion_and_settings_are_real_user_flows(self) -> None:
        home = (MINIPROGRAM / "pages" / "home" / "home.wxml").read_text(encoding="utf-8")
        profile = (MINIPROGRAM / "pages" / "profile" / "profile.wxml").read_text(encoding="utf-8")
        settings = (MINIPROGRAM / "pages" / "settings" / "settings.wxml").read_text(encoding="utf-8")
        home_script = (MINIPROGRAM / "pages" / "home" / "home.js").read_text(encoding="utf-8")
        settings_script = (MINIPROGRAM / "pages" / "settings" / "settings.js").read_text(encoding="utf-8")
        profile_helper = (MINIPROGRAM / "utils" / "profile.js").read_text(encoding="utf-8")
        app_config = json.loads((MINIPROGRAM / "app.json").read_text(encoding="utf-8"))

        self.assertEqual(home.count('open-type="getPhoneNumber"'), 0)
        self.assertNotIn("保存资料并授权手机号", home)
        self.assertNotIn("微信会弹出手机号授权确认", home)
        self.assertNotIn("phone-authorization-guide", home)
        self.assertNotIn("permission-feedback", settings)
        self.assertNotIn("点击后由微信弹出授权确认", settings)
        self.assertIn('open-type="getPhoneNumber"', settings)
        self.assertNotIn("profile.showPhoneAuthorizationFailure(event.detail)", home_script)
        self.assertIn("profile.showPhoneAuthorizationFailure(event.detail)", settings_script)
        self.assertIn("errno === 102", profile_helper)
        self.assertIn("errno === 1400001", profile_helper)
        self.assertIn("wx.showToast", profile_helper)
        for source in (home, settings, home_script, settings_script):
            for phrase in ("phoneAuthorizationMessage", "微信没有返回手机号", "真机上会出现", "请联系工作人员"):
                self.assertNotIn(phrase, source)
        self.assertNotIn("稍后再说", home)
        self.assertNotIn("稍后再授权手机号", home)
        self.assertIn('wx:if="{{!profileCompleted}}"', profile)
        self.assertIn("我的金币", profile)
        self.assertIn("退出账号", settings)
        self.assertIn("注销账号", settings)
        self.assertIn("pages/settings/settings", app_config["pages"])

    def test_watch_duration_replaces_cumulative_points_across_customer_pages(self) -> None:
        for page in ("videos", "exchange"):
            markup = (MINIPROGRAM / "pages" / page / f"{page}.wxml").read_text(encoding="utf-8")
            script = (MINIPROGRAM / "pages" / page / f"{page}.js").read_text(encoding="utf-8")
            self.assertIn("累计观看", markup, page)
            self.assertIn("formatWatchDuration", script, page)
        profile_markup = (MINIPROGRAM / "pages" / "profile" / "profile.wxml").read_text(encoding="utf-8")
        self.assertIn('bindtap="openCoins"', profile_markup)
        self.assertNotIn('bindtap="openBindInvite"', profile_markup)
        invite_markup = (MINIPROGRAM / "pages" / "invite" / "invite.wxml").read_text(encoding="utf-8")
        self.assertIn('bindtap="openBindInvite"', invite_markup)
        exchange = (MINIPROGRAM / "pages" / "exchange" / "exchange.wxml").read_text(encoding="utf-8")
        self.assertIn("balance-value-compact", exchange)
        formatter = (MINIPROGRAM / "utils" / "format.js").read_text(encoding="utf-8")
        for expected in ('return "-"', '`${hours}时`', '`${hours}时${minutes}分`'):
            self.assertIn(expected, formatter)

    def test_gift_detail_is_a_full_screen_page_and_records_have_cancelled_tab(self) -> None:
        app_config = json.loads((MINIPROGRAM / "app.json").read_text(encoding="utf-8"))
        exchange = (MINIPROGRAM / "pages" / "exchange" / "exchange.wxml").read_text(encoding="utf-8")
        exchange_js = (MINIPROGRAM / "pages" / "exchange" / "exchange.js").read_text(encoding="utf-8")
        detail = (MINIPROGRAM / "pages" / "gift-detail" / "gift-detail.wxml").read_text(encoding="utf-8")
        detail_style = (MINIPROGRAM / "pages" / "gift-detail" / "gift-detail.wxss").read_text(encoding="utf-8")
        records_js = (MINIPROGRAM / "pages" / "records" / "records.js").read_text(encoding="utf-8")
        records = (MINIPROGRAM / "pages" / "records" / "records.wxml").read_text(encoding="utf-8")

        self.assertIn("pages/gift-detail/gift-detail", app_config["pages"])
        self.assertNotIn("product-sheet", exchange)
        self.assertNotIn("showGiftDetail", exchange_js)
        self.assertIn("/pages/gift-detail/gift-detail", exchange_js)
        self.assertIn('mode="widthFix"', detail)
        self.assertIn("sticky-action", detail)
        self.assertIn("position: fixed", detail_style)
        self.assertIn('{ value: "cancelled", label: "已取消" }', records_js)
        self.assertIn('wx:if="{{item.canShowVoucher}}"', records)

    def test_admin_watch_page_defaults_to_member_summary_with_drilldown(self) -> None:
        markup = (ROOT / "admin" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn("会员观看汇总", markup)
        self.assertIn('id="watch-search"', markup)
        self.assertIn('id="watch-pagination"', markup)
        self.assertIn('id="watch-detail-panel"', markup)
        self.assertNotIn("心跳次数", markup)
        self.assertIn("mode: 'users'", script)
        self.assertIn("mode: 'details'", script)
        self.assertIn("loadWatchUserDetails", script)

    def test_admin_video_actions_include_confirmed_single_and_bulk_delete(self) -> None:
        markup = (ROOT / "admin" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn('data-video-bulk="DELETE"', markup)
        self.assertIn("video-delete-button", script)
        self.assertIn("确认删除这条视频？", script)
        self.assertIn("确认批量删除视频？", script)
        self.assertIn("method: 'DELETE'", script)
        self.assertIn("已有观看时长与积分记录会保留", script)

    def test_admin_watch_duration_is_precise_to_seconds(self) -> None:
        markup = (ROOT / "admin" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function preciseDurationLabel(seconds)", script)
        self.assertIn("remainingSeconds", script)
        self.assertIn("`${remainingSeconds}秒`", script)
        self.assertNotIn("minutesLabel(", script)
        self.assertNotIn("累计有效观看（分钟）", markup)

    def test_admin_branding_uses_hydrogen_zhixing_identity(self) -> None:
        markup = (ROOT / "admin" / "index.html").read_text(encoding="utf-8")
        styles = (ROOT / "admin" / "calm-console.css").read_text(encoding="utf-8")

        self.assertIn("<title>氢氧知行运营后台</title>", markup)
        self.assertIn('<link rel="icon" type="image/png" href="/media/defaults/admin-brand-logo.png">', markup)
        self.assertIn("<strong>氢氧知行运营后台</strong>", markup)
        self.assertIn("内容、会员、积分与门店运营", markup)
        self.assertIn("<h1>登录运营后台</h1>", markup)
        self.assertIn("<strong>氢氧知行</strong>", markup)
        self.assertEqual(markup.count('/media/defaults/admin-brand-logo.png'), 3)
        self.assertNotIn('<span class="brand-mark">H₂</span>', markup)
        self.assertNotIn("康养综合管理后台", markup)
        self.assertNotIn("<h1>欢迎回来</h1>", markup)
        self.assertIn(".login-shell::before", styles)
        self.assertIn(".brand-mark img", styles)
        self.assertIn("background:linear-gradient(135deg, #3b82f6, #2563eb)", styles)
        self.assertIn("background: #eff6ff", styles)
        self.assertIn("@media (prefers-reduced-motion: reduce)", styles)
        self.assertNotIn("#087568", styles)


if __name__ == "__main__":
    unittest.main()
