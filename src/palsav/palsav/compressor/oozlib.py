import os
import sys
import platform
import importlib
import logging
from pathlib import Path
logger = logging.getLogger(__name__)
from palsav.compressor import Compressor, SaveType
class OodleCompressor:
    Kraken = 8
    Mermaid = 9
    Selkie = 11
    Hydra = 12
    Leviathan = 13
class OodleLevel:
    SuperFast = 1
    VeryFast = 2
    Fast = 3
    Normal = 4
    Optimal1 = 5
    Optimal2 = 6
    Optimal3 = 7
    Optimal4 = 8
    Optimal5 = 9
    HyperFast1 = -1
    HyperFast2 = -2
    HyperFast3 = -3
    HyperFast4 = -4
class OozLib(Compressor):
    def __init__(self):
        self.SAFE_SPACE_PADDING = 128
        self.__load_ooz()
    def __load_ooz(self):
        lib_path = ''
        if sys.platform == 'win32':
            lib_path = 'windows'
        elif sys.platform == 'linux':
            arch = platform.machine().lower()
            if 'aarch64' in arch or 'arm' in arch:
                lib_path = 'linux_arm64'
            elif 'x86_64' in arch or 'amd64' in arch:
                lib_path = 'linux_x86_64'
            else:
                raise Exception(f'Unsupported Linux architecture: {arch}')
        elif sys.platform == 'darwin':
            arch = platform.machine().lower()
            if 'arm64' in arch:
                lib_path = 'mac_arm64'
            elif 'x86_64' in arch:
                lib_path = 'mac_x86_64'
            else:
                raise Exception(f'Unsupported Mac architecture: {arch}')
        else:
            raise Exception(f'Unsupported platform: {sys.platform}')
        local_ooz_path = Path(__file__).resolve().parent.parent / 'lib' / lib_path
        module_path = Path(__file__).resolve()
        source_root = (
            module_path.parents[4]
            if len(module_path.parents) > 4
            else module_path.parent
        )
        bundle_root = Path(getattr(sys, '_MEIPASS', source_root))
        runtime_path = bundle_root / 'runtime'

        # ``src/palsav/palooz`` is also a source directory.  A test runner can
        # import it first as an empty namespace package, which would otherwise
        # fail only when decompress() is called.  Accept only the compiled API
        # and retry with the bundled runtime directory ahead of that namespace.
        loaded = sys.modules.get('palooz')
        if loaded is not None and not (
            hasattr(loaded, 'compress') and hasattr(loaded, 'decompress')
        ):
            sys.modules.pop('palooz', None)

        candidates = (local_ooz_path, runtime_path)
        last_error = None
        for candidate in candidates:
            if not candidate.is_dir():
                continue
            candidate_text = str(candidate)
            if candidate_text in sys.path:
                sys.path.remove(candidate_text)
            sys.path.insert(0, candidate_text)
            importlib.invalidate_caches()
            try:
                palooz = importlib.import_module('palooz')
            except ImportError as exc:
                last_error = exc
                continue
            if hasattr(palooz, 'compress') and hasattr(palooz, 'decompress'):
                self.palooz = palooz
                return
            sys.modules.pop('palooz', None)

        raise ImportError(
            "palooz Oodle拡張を読み込めません。対応するpaloozバイナリを"
            f"{local_ooz_path}または{runtime_path}に配置してください"
        ) from last_error
    def compress(self, data: bytes, save_type: int) -> bytes:
        logger.info('paloozで圧縮を開始します…')
        uncompressed_len = len(data)
        if uncompressed_len == 0:
            raise ValueError('圧縮する入力データを空にはできません。')
        if save_type != SaveType.PLM.value:
            raise ValueError(f'未対応の圧縮形式: 0x{save_type:02X}（0x31 PLMのみ対応）')
        logger.debug('Compressing data...')
        compressed_data = self.palooz.compress(OodleCompressor.Kraken, OodleLevel.Normal, data, uncompressed_len)
        if not compressed_data:
            raise RuntimeError(f'palooz圧縮に失敗したか空の結果が返されました（コード: {compressed_data}）')
        compressed_len = len(compressed_data)
        magic_bytes = self._get_magic(save_type)
        logger.info(f'圧縮成功、圧縮後サイズ: {compressed_len:,} バイト')
        logger.debug('File information (Compress):')
        logger.debug(f"  Magic bytes: {magic_bytes.decode('ascii', errors='ignore')}")
        logger.debug(f'  Save type: 0x{save_type:02X}')
        logger.debug(f'  Compressed size: {compressed_len:,} bytes')
        logger.debug(f'  Uncompressed size: {uncompressed_len:,} bytes')
        logger.debug(f'  Hex dump: {compressed_data.hex()[:64]}')
        sav_data = self.build_sav(compressed_data, uncompressed_len, compressed_len, magic_bytes, save_type)
        return sav_data
    def decompress(self, data: bytes) -> tuple[bytes, int]:
        logger.info('paloozで展開を開始します…')
        if not data:
            raise ValueError('SAVデータを空にはできません')
        format_result = self.check_sav_format(data)
        if format_result == 0:
            raise ValueError('PLZ形式（Zlib）を検出しました。この処理はPLM形式（Oodle）のみ対応します')
        elif format_result == -1:
            raise ValueError('不明なSAVファイル形式です')
        uncompressed_len, compressed_len, magic, save_type, data_offset = self._parse_sav_header(data)
        logger.debug('File information (Decompress):')
        logger.debug(f"  Magic bytes: {magic.decode('ascii', errors='ignore')}")
        logger.debug(f'  Save type: 0x{save_type:02X}')
        logger.debug(f'  Compressed size: {compressed_len:,} bytes')
        logger.debug(f'  Uncompressed size: {uncompressed_len:,} bytes')
        logger.debug(f'  Data offset: {data_offset} bytes')
        logger.debug('Detected PLM format (Oodle), starting decompression...')
        compressed_data = data[data_offset:data_offset + compressed_len]
        decompressed = self.palooz.decompress(compressed_data, uncompressed_len)
        if len(decompressed) != uncompressed_len:
            raise ValueError(f'展開後データ長{len(decompressed)}が想定値{uncompressed_len}と一致しません')
        logger.info(f'展開成功、展開後サイズ: {len(decompressed):,} バイト')
        return (decompressed, save_type)
