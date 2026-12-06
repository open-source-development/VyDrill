"""How the text that an external tool writes is decoded.

Every external tool the application drives — FFmpeg, FFprobe, the JavaScript
runtime, pip — writes UTF-8.  Windows, however, decodes a captured pipe with
the *locale* codec unless the encoding is named, and a Western locale codec
(cp1252) cannot represent the characters that a video's own metadata carries:
a title in Japanese, an emoji in a channel name, a stray byte in a
description.  When that decode fails, the reader thread inside
:mod:`subprocess` dies, the captured output comes back **empty**, and the
application reads the silence as "the tool said nothing".

The consequence is not a crash but a lie.  FFprobe exits with the code 0 and
writes a perfectly good JSON document, but the application receives nothing,
finds no streams in it, and reports a finished download as broken — which is
exactly the kind of red error row the interface must not show for a file that
was in fact written correctly.

The encoding is therefore always named explicitly, and bytes that are not
valid UTF-8 are replaced rather than allowed to abort the read.  A mangled
character in a title is a cosmetic problem; an empty answer from the tool is
a functional one.
"""

from __future__ import annotations

#: The encoding every external tool writes its output in.
TOOL_OUTPUT_ENCODING = "utf-8"

#: What happens to bytes that are not valid UTF-8.
#:
#: ``replace`` keeps the read going: the odd byte becomes a replacement
#: character in a title, while the rest of the answer — the streams, the
#: version, the error message — survives intact.
TOOL_OUTPUT_ERRORS = "replace"
