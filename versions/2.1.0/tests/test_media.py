"""Short synthetic export/synchronization integration tests; artifacts retained."""
from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import struct
import sys
import unittest
from unittest.mock import patch
import uuid
import wave

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT / 'scripts'))
from common import ClipError, fingerprint, probe_media, run_command
from media import export_clip, source_duration


def _tools():
    bundled = PACKAGE_ROOT.parent.parent / 'motion-render-test/ffmpeg/ffmpeg-9.1-essentials_build/bin'
    return tuple(shutil.which(name) or (str(bundled / (name+'.exe')) if (bundled/(name+'.exe')).is_file() else None)
                 for name in ('ffmpeg', 'ffprobe'))


FFMPEG, FFPROBE = _tools()


@unittest.skipUnless(FFMPEG and FFPROBE, 'Existing FFmpeg/FFprobe required; no installation attempted')
class MediaExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_root = PACKAGE_ROOT / '.validation' / ('media21-' + uuid.uuid4().hex)
        cls.run_root.mkdir(parents=True, exist_ok=False)

    def root(self, label):
        path = self.run_root / label
        path.mkdir(exist_ok=False)
        return path

    def source(self, root, *, audio=True, origin=0, delay=0.0, hdr=False):
        source = root/'source.mov'
        command = [FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-n',
                   '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=25:duration=8']
        if audio:
            command += ['-itsoffset', str(delay), '-f', 'lavfi', '-i',
                        'sine=frequency=440:sample_rate=48000:duration=8', '-map', '0:v:0', '-map', '1:a:0']
        else:
            command += ['-map', '0:v:0']
        command += ['-c:v', 'libx264', '-preset', 'fast', '-g', '25', '-keyint_min', '25',
                    '-sc_threshold', '0', '-bf', '2', '-pix_fmt', 'yuv422p10le' if hdr else 'yuv420p']
        if hdr:
            command += ['-color_primaries', 'bt2020', '-color_trc', 'arib-std-b67', '-colorspace', 'bt2020nc',
                        '-x264-params', 'colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc', '-movflags', '+write_colr']
        if audio:
            command += ['-c:a', 'aac', '-b:a', '96k', '-shortest']
        if origin:
            command += ['-output_ts_offset', str(origin)]
        command += [str(source)]
        run_command(command, root/'fixture-logs', 'fixture')
        return source, probe_media(source, FFPROBE, root/'source-probe')

    def export(self, source, info, root, *, start=.8, end=2.37, mode='accurate', external=None, **kw):
        result = export_clip(source=source, source_info=info,
            clip={'clip_id':'C001','topic_id':'T001','topic_title':'测试话题',
                  'start':start,'end':end,'match_start':start,'stem':'001'},
            ffmpeg=FFMPEG, ffprobe=FFPROBE, target_dir=root/'delivery', work_dir=root/'private',
            export_settings={'mode':mode,'preset':'fast','crf':18}, external_audio=external, **kw)
        return result

    def external(self, root, seconds=8):
        path = root/'aligned.wav'
        with wave.open(str(path),'wb') as out:
            out.setparams((1,2,48000,0,'NONE','not compressed'))
            data = bytearray()
            for n in range(round(seconds*48000)):
                t=n/48000
                value=.2*math.sin(2*math.pi*(700*t+60*t*t))
                data.extend(struct.pack('<h',round(value*32767)))
            out.writeframes(data)
        return {'path':str(path),'fingerprint':fingerprint(path),'duration':seconds}

    def decode(self, path, root, label):
        target=root/(label+'.wav')
        run_command([FFMPEG,'-hide_banner','-nostdin','-loglevel','error','-n','-i',str(path),
                     '-map','0:a:0','-ar','48000','-ac','1','-c:a','pcm_s16le',str(target)],root/'decode-logs',label)
        with wave.open(str(target),'rb') as w:
            return struct.unpack('<'+'h'*w.getnframes(),w.readframes(w.getnframes()))

    def test_source_duration_nonzero_origin(self):
        self.assertEqual(source_duration({'format':{'start_time':'5','duration':'13'},
              'streams':[{'codec_type':'video','start_time':'5','duration':'8'}]}),8)

    def test_accurate_export_and_cache_does_not_repeat_probe(self):
        root=self.root('accurate-cache'); source,info=self.source(root)
        result=self.export(source,info,root)
        self.assertTrue(result['reencoded']); self.assertFalse(result['audio_replaced'])
        self.assertEqual(result['source_start'],.8); self.assertEqual(result['source_end'],2.37)
        self.assertAlmostEqual(result['duration'],1.57,delta=result['precision_seconds'])
        self.assertEqual(result['subtitle_start'],.8)
        with patch('media.probe_media',side_effect=AssertionError('cache must reuse measured facts')):
            resumed=self.export(source,info,root)
        self.assertTrue(resumed['reused'])
        self.assertEqual({k:v for k,v in result.items() if k!='reused'}, {k:v for k,v in resumed.items() if k!='reused'})
        self.assertEqual([p.name for p in (root/'delivery').iterdir()],['001.mov'])

    def test_copy_bframes_expands_boundaries_and_keeps_hdr(self):
        root=self.root('copy-hdr'); source,info=self.source(root,hdr=True)
        result=self.export(source,info,root,mode='copy',start=1.34,end=4.43)
        self.assertFalse(result['reencoded']); self.assertFalse(result['audio_replaced'])
        self.assertLessEqual(result['actual_source_start'],1.34)
        self.assertGreaterEqual(result['actual_source_end'],4.43-1/25)
        self.assertEqual(result['subtitle_start'],result['actual_source_start'])
        self.assertEqual(result['subtitle_end'],result['actual_source_end'])
        self.assertGreater(result['subtitle_end']-result['subtitle_start'],4.43-1.34)
        self.assertEqual(result['probe_facts']['video']['pix_fmt'],'yuv422p10le')
        self.assertEqual(result['probe_facts']['video']['color_transfer'],'arib-std-b67')
        command_files=list((root/'private'/'logs').glob('export*.command.json'))
        command=json.loads(command_files[0].read_text(encoding='utf-8'))['argv']
        self.assertEqual(command[command.index('-c:v')+1],'copy')
        self.assertEqual(command[command.index('-c:a')+1],'copy')

    def test_external_copy_replaces_audio_at_actual_video_time(self):
        root=self.root('replace-copy'); source,info=self.source(root)
        external=self.external(root)
        result=self.export(source,info,root,mode='copy',start=1.34,end=4.43,external=external)
        self.assertTrue(result['audio_replaced']); self.assertFalse(result['reencoded'])
        decoded=self.decode(result['file'],root,'decoded')
        # Compare a chirp window to the known aligned input at the actual video
        # time. The native 440 Hz sine cannot pass this waveform match.
        video_offset=result['video_start_time']
        # Decoding only the audio track writes WAV from the first audio PTS,
        # rather than retaining the MOV container's initial timestamp gap.
        i=round((video_offset+.6-result['audio_start_time'])*48000); n=16000
        y=[float(value) for value in decoded[i:i+n]]
        t0=result['actual_source_start']+.6
        x=[.2*32767*math.sin(2*math.pi*(700*(t0+j/48000)+60*(t0+j/48000)**2)) for j in range(len(y))]
        y_mean=sum(y)/len(y); x_mean=sum(x)/len(x)
        y=[value-y_mean for value in y]; x=[value-x_mean for value in x]
        denominator=math.sqrt(sum(value*value for value in x)*sum(value*value for value in y))
        corr=sum(a*b for a,b in zip(x,y))/denominator
        self.assertGreater(corr,.90,(corr,result))
        self.assertLess(abs(result['audio_video_offset']),.10)

    def test_external_accurate_and_video_without_original_audio(self):
        root=self.root('replace-noaudio'); source,info=self.source(root,audio=False)
        external=self.external(root)
        result=self.export(source,info,root,external=external)
        self.assertTrue(result['audio_replaced']); self.assertTrue(result['reencoded'])
        self.assertEqual(result['probe_facts']['audio']['codec_name'],'aac')
        self.assertAlmostEqual(result['duration'],1.57,delta=.1)

    def test_pcm24_extensible_and_rf64_export_and_cache(self):
        root=self.root('pcm24-rf64'); source,info=self.source(root)
        original=self.external(root)
        for rf64 in ('never','always'):
            audio=root/('pcm24-'+rf64+'.wav')
            run_command([FFMPEG,'-nostdin','-hide_banner','-v','error','-n',
                         '-i',original['path'],'-ac','2','-ar','48000',
                         '-c:a','pcm_s24le','-rf64',rf64,str(audio)],root/'fixture-logs','pcm24-'+rf64)
            with audio.open('rb') as stream:
                header=stream.read(256)
            self.assertEqual(header[:4],b'RF64' if rf64=='always' else b'RIFF')
            fmt=header.index(b'fmt ')
            self.assertEqual(struct.unpack_from('<H',header,fmt+8)[0],65534)
            external={'path':str(audio),'fingerprint':fingerprint(audio),'duration':8}
            for mode in ('copy','accurate'):
                destination=root/(rf64+'-'+mode)
                result=self.export(source,info,destination,mode=mode,start=1.34,end=4.43,external=external)
                self.assertTrue(result['audio_replaced'])
                self.assertEqual(result['reencoded'],mode=='accurate')
                self.assertEqual(result['probe_facts']['audio']['channels'],2)
                self.assertAlmostEqual(result['duration'],result['actual_source_end']-result['actual_source_start'],delta=.1)
                with patch('media.probe_media',side_effect=AssertionError('cached external WAV must not be reprobed')):
                    resumed=self.export(source,info,destination,mode=mode,start=1.34,end=4.43,external=external)
                self.assertTrue(resumed['reused'])

    def test_compressed_wav_refused_before_mux(self):
        root=self.root('compressed-wav'); source,info=self.source(root)
        original=self.external(root)
        compressed=root/'compressed.wav'
        run_command([FFMPEG,'-nostdin','-hide_banner','-v','error','-n',
                     '-i',original['path'],'-c:a','adpcm_ima_wav',str(compressed)],root/'fixture-logs','compressed')
        with self.assertRaisesRegex(ClipError,'aligned PCM WAV'):
            self.export(source,info,root,external={'path':str(compressed)})
        self.assertFalse((root/'delivery'/'001.mov').exists())

    def test_copy_nonzero_origin_tail(self):
        root=self.root('copy-nonzero'); source,info=self.source(root,origin=5)
        result=self.export(source,info,root,start=6.3,end=8,mode='copy')
        self.assertLessEqual(result['actual_source_start'],6.3)
        self.assertAlmostEqual(result['actual_source_end'],8,delta=.08)
        self.assertLess(abs(result['audio_video_offset']),.1)

    def test_accurate_nonzero_origin_and_delayed_audio(self):
        root=self.root('accurate-delay'); source,info=self.source(root,origin=5,delay=.35)
        result=self.export(source,info,root,start=.1,end=1.5)
        audio=next(s for s in info['streams'] if s['codec_type']=='audio')
        video=next(s for s in info['streams'] if s['codec_type']=='video')
        expected=float(audio['start_time'])-float(video['start_time'])-.1
        self.assertAlmostEqual(result['audio_video_offset'],expected,delta=.10)

    def test_copy_video_only_has_no_synthetic_audio(self):
        root=self.root('copy-noaudio'); source,info=self.source(root,audio=False)
        result=self.export(source,info,root,mode='copy')
        self.assertIsNone(result['probe_facts']['audio'])

    def test_external_missing_coverage_rejected_before_mux(self):
        root=self.root('external-short'); source,info=self.source(root)
        external=self.external(root,seconds=2.5)
        with self.assertRaisesRegex(ClipError,'does not cover'):
            self.export(source,info,root,mode='copy',external=external)
        self.assertFalse((root/'delivery'/'001.mov').exists())

    def test_changed_settings_and_audio_cannot_reuse(self):
        root=self.root('signature'); source,info=self.source(root)
        self.export(source,info,root)
        with self.assertRaisesRegex(ClipError,'does not match'):
            self.export(source,info,root,mode='copy')
        with self.assertRaisesRegex(ClipError,'does not match'):
            self.export(source,info,root,external=self.external(root))

    def test_changed_output_blocks_cache(self):
        root=self.root('tamper'); source,info=self.source(root)
        result=self.export(source,info,root)
        with Path(result['file']).open('ab') as stream:
            stream.write(b'changed')
        with self.assertRaisesRegex(ClipError,'fingerprint changed'):
            self.export(source,info,root)

    def test_untracked_and_invalid_range_preserved(self):
        root=self.root('untracked'); source,info=self.source(root)
        (root/'delivery').mkdir(); target=root/'delivery'/'001.mov'; target.write_bytes(b'preserved')
        with self.assertRaisesRegex(ClipError,'no matching private media cache'):
            self.export(source,info,root)
        self.assertEqual(target.read_bytes(),b'preserved')
        with self.assertRaisesRegex(ClipError,'inside source-relative'):
            self.export(source,info,root,start=2,end=9)


if __name__=='__main__':
    unittest.main(verbosity=2)
