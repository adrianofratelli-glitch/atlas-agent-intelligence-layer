"""Change only the live model pair; dry-run by default, never reset demo data."""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from scripts.isolation import guard


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--primary', default='claude-sonnet-5-5')
    parser.add_argument('--fallback', default='gpt-6.2-sol')
    args = parser.parse_args()
    if args.primary == args.fallback:
        raise SystemExit('Primary and fallback must be different models')
    if not args.primary.startswith('claude-') or not args.fallback.startswith('gpt-'):
        raise SystemExit('Configure a Claude primary and a GPT fallback')
    collection = db.ai_brain()['model_config']
    try:
        docs = await collection.find({'active': True}).to_list(None)
        if not docs:
            raise SystemExit('No active model config; nothing changed')
        print(f'{db.DB_BRAIN}: {len(docs)} active configs -> {args.primary} / {args.fallback}')
        if args.apply:
            guard(db.DB_MAIN, db.DB_BRAIN, what='configure model fallback')
            result = await collection.update_many({'active': True}, {'$set': {
                'primary.model': args.primary, 'primary.provider': 'anthropic',
                'fallback.model': args.fallback, 'fallback.provider': 'openai'}})
            print(f'Updated {result.modified_count} configs; all other fields preserved')
    finally:
        await db.get_client().close()


if __name__ == '__main__':
    asyncio.run(main())
