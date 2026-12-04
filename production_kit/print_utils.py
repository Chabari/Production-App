import pyqrcode


def production_qr(data, scale=4):
	"""Return a PNG data URI of a QR code for `data`, for use as <img src> in print formats.

	Rendered server-side because wkhtmltopdf runs with JavaScript disabled.
	"""
	if not data:
		return ""
	qr = pyqrcode.create(str(data), error="M")
	return "data:image/png;base64," + qr.png_as_base64_str(scale=int(scale), quiet_zone=2)
