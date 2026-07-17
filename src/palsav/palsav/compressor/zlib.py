import zlib
import logging
logger = logging.getLogger(__name__)
from palsav.compressor import Compressor, SaveType
class Zlib(Compressor):
    def __init__(self):
        self.SAFE_SPACE_PADDING = 128
    def compress(self, data: bytes, save_type: int) -> bytes:
        logger.info('zlibで圧縮を開始します…')
        uncompressed_len = len(data)
        compressed_data = zlib.compress(data)
        compressed_len = len(compressed_data)
        if save_type != 50:
            raise Exception(f'未対応の圧縮形式: 0x{save_type:02X}（0x32 double zlibのみ対応）')
        compressed_data = zlib.compress(compressed_data)
        magic_bytes = self._get_magic(save_type)
        logger.debug('File information (Compress):')
        logger.debug(f"  Magic bytes: {magic_bytes.decode('ascii', errors='ignore')}")
        logger.debug(f'  Save type: 0x{save_type:02X}')
        logger.debug(f'  Compressed size: {compressed_len:,} bytes')
        logger.debug(f'  Uncompressed size: {uncompressed_len:,} bytes')
        logger.debug(f'  Hex dump: {compressed_data.hex()[:64]}')
        sav_data = self.build_sav(compressed_data, uncompressed_len, compressed_len, magic_bytes, save_type)
        return sav_data
    def decompress(self, data: bytes) -> tuple[bytes, int]:
        logger.info('zlibで展開を開始します…')
        format_result = self.check_sav_format(data)
        if format_result is None:
            raise ValueError('不明なセーブ形式です')
        if format_result == SaveType.PLM:
            raise ValueError('PLM形式（Oodle）を検出しました。この処理はPLZ形式（Zlib）のみ対応します')
        uncompressed_len, compressed_len, magic, save_type, data_offset = self._parse_sav_header(data)
        logger.debug('File information (Decompress):')
        logger.debug(f"  Magic bytes: {magic.decode('ascii', errors='ignore')}")
        logger.debug(f'  Save type: 0x{save_type:02X}')
        logger.debug(f'  Compressed size: {compressed_len:,} bytes')
        logger.debug(f'  Uncompressed size: {uncompressed_len:,} bytes')
        logger.debug('Detected PLZ format (Zlib), starting decompression...')
        uncompressed_data = zlib.decompress(data[data_offset:])
        if save_type == SaveType.PLZ.value:
            if compressed_len != len(uncompressed_data):
                raise Exception(f'圧縮データ長が正しくありません: {compressed_len}')
            uncompressed_data = zlib.decompress(uncompressed_data)
        if uncompressed_len != len(uncompressed_data):
            raise Exception(f'展開後データ長が正しくありません: {uncompressed_len} != {len(uncompressed_data)}')
        logger.info(f'展開成功、展開後サイズ: {len(uncompressed_data):,} バイト')
        return (uncompressed_data, save_type)
