"""Tests for scripts/invoice_helpers.py — platform URL extractors."""
from invoice_helpers import extract_nuonuo_short_url


class TestNuonuoShortURLExtraction:
    def test_real_short_link_wins_over_qr_image_url(self):
        """Regression: /allow/service/getEwmImg.do was being picked as `…/allow`.

        Body contains both the QR image URL (with /allow path) and the real
        short link. Extractor must return the real short link.
        """
        body = (
            '<img src="https://nnfp.jss.com.cn/allow/service/getEwmImg.do'
            '?content=https://nnfp.jss.com.cn/atmQ9sGqZg-14Zm6">'
            '<a href="foo">https://nnfp.jss.com.cn/atmQ9sGqZg-14Zm6</a>'
        )
        result = extract_nuonuo_short_url(body)
        assert result == "NUONUO_SHORT:https://nnfp.jss.com.cn/atmQ9sGqZg-14Zm6"

    def test_returns_none_when_only_api_paths_present(self):
        """Defensive: body has only the QR image URL, no real short link.

        Pre-v5.5 this would return the /allow URL and downstream would fail
        with 'failed to resolve nuonuo short link'. v5.5 returns None so
        the email is (correctly) categorized as unresolved.
        """
        body = (
            '<img src="https://nnfp.jss.com.cn/allow/service/getEwmImg.do?'
            'content=xyz">'
        )
        result = extract_nuonuo_short_url(body)
        assert result is None

    def test_scan_invoice_spa_route_still_excluded(self):
        """Regression guard for pre-v5.5 filter (/scan-invoice/ SPA routes)."""
        body = (
            '<a>https://nnfp.jss.com.cn/scan-invoice/printQrcode?paramList=xyz</a>'
            '<a>https://nnfp.jss.com.cn/atmQ9sGqZg-14Zm6</a>'
        )
        result = extract_nuonuo_short_url(body)
        assert result == "NUONUO_SHORT:https://nnfp.jss.com.cn/atmQ9sGqZg-14Zm6"

    def test_empty_body_returns_none(self):
        assert extract_nuonuo_short_url("") is None
        assert extract_nuonuo_short_url("no nuonuo urls here") is None


class TestHtmlEntityDecoding:
    """v5.11.2: extractors must html-unescape the body before URL extraction.

    Forwarded emails (Gmail re-encodes & as &amp; on forward) and some
    platforms' original HTML (易开开 kpbyd.com) entity-encode & inside URLs.
    The chinatax API returns HTTP 400 for &amp;-polluted query strings
    (verified 2026-08-08), and extract_fpyun_url's literal `&type=1`
    pattern silently missed `&amp;type=1`.
    """

    # Real URL shape from the forwarded 智云发票 email (invoice
    # 26322000005376737386) that failed in the 2026-0701-0831 batch.
    _FWD_GDBWJF_BODY = (
        '<a href="https://dppt.jiangsu.chinatax.gov.cn:8443/kpfw/fpjfzz/v1/'
        'exportDzfpwjEwm?Wjgs=PDF&amp;Jym=7919&amp;Fphm=26322000005376737386'
        '&amp;Kprq=20260701182600&amp;Czsj=1782901602509">下载PDF</a>'
    )

    def test_gdbwjf_decodes_amp_entities(self):
        from invoice_helpers import extract_gdbwjf_url
        url = extract_gdbwjf_url(self._FWD_GDBWJF_BODY)
        assert url is not None
        assert "&amp;" not in url
        assert url == (
            "https://dppt.jiangsu.chinatax.gov.cn:8443/kpfw/fpjfzz/v1/"
            "exportDzfpwjEwm?Wjgs=PDF&Jym=7919&Fphm=26322000005376737386"
            "&Kprq=20260701182600&Czsj=1782901602509"
        )

    def test_gdbwjf_ofd_to_pdf_flip_with_entities(self):
        """OFD→PDF format flip must still work on an entity-encoded body."""
        from invoice_helpers import extract_gdbwjf_url
        body = (
            'https://dppt.jiangsu.chinatax.gov.cn:8443/kpfw/fpjfzz/v1/'
            'exportDzfpwjEwm?Wjgs=OFD&amp;Jym=AAAA&amp;Fphm=123&amp;'
            'Kprq=20260101000000&amp;Czsj=1700000000000'
        )
        url = extract_gdbwjf_url(body)
        assert url is not None
        assert "Wjgs=PDF" in url
        assert "&amp;" not in url

    def test_fpyun_matches_entity_encoded_type_param(self):
        """Pre-v5.11.2 the literal `&type=1` pattern missed `&amp;type=1`
        entirely — the email was silently classified MANUAL."""
        from invoice_helpers import extract_fpyun_url
        body = (
            'https://sdapi.fpyun.com.cn/invoice/qd/download/getInvoiceFile'
            '?fptqm=ABC123xyz&amp;type=1'
        )
        url = extract_fpyun_url(body)
        assert url == (
            "https://sdapi.fpyun.com.cn/invoice/qd/download/getInvoiceFile"
            "?fptqm=ABC123xyz&type=1"
        )

    def test_clean_body_unaffected(self):
        """Regression guard: bodies without entities extract identically."""
        from invoice_helpers import extract_gdbwjf_url
        body = (
            'https://dppt.guangdong.chinatax.gov.cn:8443/kpfw/fpjfzz/v1/'
            'exportDzfpwjEwm?Wjgs=PDF&Jym=E4AB&Fphm=25442000000673831496'
            '&Kprq=20251031093346&Czsj=1761874431758'
        )
        assert extract_gdbwjf_url(body) == body
