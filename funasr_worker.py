"""Run with the existing FunASR Python interpreter; WAV and JSON stay local."""
import argparse
import json
from pathlib import Path


def main():
    cli = argparse.ArgumentParser()
    for arg in ('audio', 'output', 'model', 'vad', 'punc'):
        cli.add_argument(f'--{arg}', type=Path, required=True)
    cli.add_argument('--ncpu', type=int, default=4)
    args = cli.parse_args()
    for model in (args.model, args.vad, args.punc):
        if not model.is_dir():
            cli.error('缺少本地模型目录')
    from funasr import AutoModel
    model = AutoModel(model=str(args.model), vad_model=str(args.vad), punc_model=str(args.punc),
                      device='cpu', ncpu=args.ncpu, disable_update=True, trust_remote_code=False,
                      disable_pbar=True)
    result = model.generate(input=str(args.audio), batch_size_s=60, sentence_timestamp=True)
    item = result[0] if result else {}
    output = {'text': str(item.get('text') or '').strip(), 'sentences': item.get('sentence_info') or []}
    args.output.write_text(json.dumps(output, ensure_ascii=False, default=lambda obj: obj.tolist()), encoding='utf-8')


if __name__ == '__main__':
    main()
