"""Offline protocol and fixture checks. Use the selected checkout's vendor/src on PYTHONPATH."""
import asyncio
import json
import sys
from types import SimpleNamespace
from study import PLAN, SYSTEMS, check, digest, load_cases, prepare


def reply(*pairs):
    calls = [{'id': 'example-' + name, 'function':
              {'name': name, 'arguments': json.dumps(args)}} for name, args in pairs]
    return SimpleNamespace(content='' if calls else 'Done.', tool_calls=calls)


class Offline:
    def __init__(self, buffered):
        draft = reply(('think', {'thought': 'Note.'}))
        self.calls = []
        self.responses = iter([
            reply(('memory_read', {'bank_id': 'knowledge'})),
            *([draft] if buffered else []),
            reply(('memory_add', {'content': 'Note.'})), reply()])

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        return next(self.responses)


async def main(arm, directory):
    cases = load_cases(directory)
    config = SYSTEMS[arm]
    fingerprints = {}
    for name, case in cases.items():
        llm = Offline(config['think_buffer'])
        carried = None if case[3] else [('kA1b2c3d', 'Transfer fixture.')]
        agent, wake = prepare(llm, arm, case, carried)
        before = agent._format_memory_bank()
        expected = next((s['cuts'][name].get('bank') for s in PLAN['sources'] if name in s['cuts']), None)
        if expected:
            check(digest(before), expected, 'bank read')
        result = await agent.process('', step_count=wake)
        check(result.should_inject, False, 'isolation')
        check([o.success for o in result.operations], [True] * (len(llm.calls)-1), 'tool receipt')
        check(agent.memory.knowledge[-1].content, 'Note.', 'write')
        check(len(llm.calls), 4 if config['think_buffer'] else 3, 'calls')
        first = llm.calls[0]
        check(first['prompt'], '<task_trajectory>\n'+case[1]+'\n</task_trajectory>', 'trajectory')
        check(len(first['message_history']), 1, 'anchor only')
        first_input = [first['message_history'], first['prompt'], before]
        fingerprints[name] = digest(json.dumps(first_input, ensure_ascii=False, sort_keys=True))
        for index, r in enumerate(llm.calls):
            check(digest(r['system']), config['conditional' if index == len(llm.calls)-1 else 'base'], 'system')
            if index:
                check((r['prompt'], r['message_history'][-1]['role']), (None, 'tool'), 'continuation')
            tools = {t['function']['name'] for t in r['tools']}
            expected = {'memory_read', 'memory_add', 'send_reminder'}
            if config['think_buffer']:
                expected = {'memory_read', 'think'} | (expected if index == 2 else set())
            check(tools, expected, 'tools')
    print(arm, 'OK', len(cases), 'cuts including stress. Input fingerprint', digest(json.dumps(fingerprints, sort_keys=True)))


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1], sys.argv[2]))
