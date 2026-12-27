"""Regression cases for mutable, fixed-width callback chroma buffers."""

import ctypes
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from generator.generate import Func, Par, Parser, PythonGenerator


def emit_callback(name, parameters):
    generator = PythonGenerator.__new__(PythonGenerator)
    generator.links = {}
    generator.file = io.StringIO()
    generator.generate_func_pointer_decorator(
        Func(name, "unsigned", parameters), replacement_name="GeneratedCallback"
    )
    namespace = {"ctypes": ctypes}
    exec(generator.file.getvalue(), namespace)
    return namespace["GeneratedCallback"]


def verify_chroma_roundtrip(testcase, decorator):
    received = []

    @decorator
    def callback(opaque, chroma, width, height, pitches, lines):
        received.append(type(chroma))
        if not isinstance(chroma, ctypes.POINTER(ctypes.c_char)):
            return 0
        # The C API exposes exactly four bytes, not a C string.
        received.append(ctypes.string_at(chroma, 4))
        ctypes.memmove(chroma, b"RV24", 4)
        pitches[0] = width[0] * 3
        lines[0] = height[0]
        return 1

    # Cross the C callback ABI via a distinct function-pointer prototype.
    native_type = ctypes.CFUNCTYPE(
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_char),
        *([ctypes.POINTER(ctypes.c_uint)] * 4),
    )
    native = ctypes.cast(callback, native_type)
    # A terminating NUL and adjacent canary avoid out-of-bounds read by the
    # historical c_char_p converter while detecting an unintended fifth-byte write.
    chroma = ctypes.create_string_buffer(b"I420X\0")
    opaque = ctypes.c_void_p()
    w, h = ctypes.c_uint(32), ctypes.c_uint(24)
    pitches, lines = (ctypes.c_uint * 3)(), (ctypes.c_uint * 3)()
    result = native(
        ctypes.byref(opaque), chroma, ctypes.byref(w), ctypes.byref(h), pitches, lines
    )
    testcase.assertEqual(received, [ctypes.POINTER(ctypes.c_char), b"I420"])
    testcase.assertEqual(result, 1)
    testcase.assertEqual(chroma.raw[:6], b"RV24X\0")
    testcase.assertEqual((pitches[0], lines[0]), (96, 24))


class MutableVideoChromaTest(unittest.TestCase):
    def test_installed_binding_roundtrip(self):
        import vlc

        verify_chroma_roundtrip(self, vlc.CallbackDecorators.VideoFormatCb)

    def test_generator_roundtrip(self):
        parameters = [
            Par("opaque", "void**", [False, False, False]),
            Par("chroma", "char*", [False, False]),
            *[
                Par(name, "unsigned*", [False, False])
                for name in ("width", "height", "pitches", "lines")
            ],
        ]
        verify_chroma_roundtrip(
            self, emit_callback("libvlc_video_format_cb", parameters)
        )

    def test_parser_and_generator_roundtrip(self):
        # Actual C declaration from libvlc_media_player.h, with a mutable
        # char pointer as documented. Exercise the vendored Tree-sitter grammar.
        header = """typedef unsigned (*libvlc_video_format_cb)(
            void **opaque, char *chroma,
            unsigned *width, unsigned *height,
            unsigned *pitches, unsigned *lines);
        """
        with TemporaryDirectory() as directory:
            path = Path(directory) / "libvlc_media_player.h"
            path.write_text(header)
            parser = Parser(
                path, "./tests/test_parser_inputs/libvlc_version_without_extra.h"
            )
            callback = next(
                cb for cb in parser.callbacks if cb.name == "libvlc_video_format_cb"
            )
            generator = PythonGenerator(parser)
            generator.file = io.StringIO()
            generator.generate_func_pointer_decorator(callback)
            namespace = {"ctypes": ctypes}
            exec(generator.file.getvalue(), namespace)
            verify_chroma_roundtrip(self, namespace["VideoFormatCb"])

    def test_unrelated_char_pointer_is_unchanged(self):
        decorator = emit_callback(
            "libvlc_test_string_cb", [Par("message", "char*", [True, False])]
        )
        self.assertEqual(decorator._argtypes_, (ctypes.c_char_p,))


if __name__ == "__main__":
    unittest.main()
