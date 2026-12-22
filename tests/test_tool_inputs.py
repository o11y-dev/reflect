import json

from reflect.tool_inputs import skill_read_paths, tool_invocations


def test_literal_wrapper_pairs_each_result_without_using_outer_success():
    code = 'text(await tools.exec_command({cmd:"git status",max_output_tokens:500})); text(await tools.exec_command({cmd:"cat /a/skills/check/SKILL.md"}));'
    output = [{'type':'input_text','text':'Script completed\nOutput:\n'},
              {'type':'input_text','text':json.dumps({'exit_code':0,'output':'clean'})},
              {'type':'input_text','text':json.dumps({'exit_code':1,'output':'missing'})}]
    row = {'tool_name':'exec','raw_attrs_json':{'gen_ai.client.tool.input':code,'process.exit.code':0},'output_preview_redacted':json.dumps(output),'status':'ok'}
    calls = tool_invocations(row)
    assert [c['status'] for c in calls] == ['ok','error']
    assert [c['wrapper_index'] for c in calls] == [0,1]
    row['output_preview_redacted'] = 'truncated output'
    assert tool_invocations(row) == [row]


def test_nonliteral_or_conditional_code_is_not_interpreted():
    for code in ['if (ok) text(await tools.exec_command({cmd:"git commit"}));',
                 'text(await tools.exec_command({cmd:command}));',
                 'text("tools.exec_command({cmd:git commit})");']:
        row = {'tool_name':'exec','input_preview_redacted':code}
        assert tool_invocations(row) == [row]


def test_literal_template_preserves_multiline_command_and_child_result():
    row = {'tool_name': 'exec', 'input_preview_redacted': (
        'text(await tools.exec_command({cmd:`printf "hello\\n"\r\npytest`}));'
    ), 'output_preview_redacted': '{"exit_code":2}'}
    child, = tool_invocations(row)
    assert child['raw_attrs_json']['gen_ai.client.tool.input']['cmd'] == 'printf "hello\n"\npytest'
    assert child['raw_attrs_json']['process.exit.code'] == 2
    row['input_preview_redacted'] = 'text(await tools.exec_command({cmd:`pytest ${tests}`}));'
    assert tool_invocations(row) == [row]


def test_skill_read_commands_distinguish_composite_results_and_mentions():
    path = '/a/skills/check/SKILL.md'
    for command in [f'echo {path}', f'rg {path} .', f'cat /tmp/input > {path}', f'sed s/foo/{path} /tmp/input', f'python -c "print(\'{path}\')"']:
        assert skill_read_paths({'command':command}, 'exec_command') == []
    assert skill_read_paths({'command':f'cat {path}'}, 'exec_command') == [(path, True)]
    assert skill_read_paths({'command':f'cat {path}\ngit status'}, 'exec_command') == [(path, False)]


def test_relative_skill_paths_use_invocation_directory(tmp_path):
    from reflect.tool_inputs import resolve_skill_path
    assert resolve_skill_path('skills/check/SKILL.md', {'gen_ai.client.tool.input': {'workdir': str(tmp_path)}}, '/other') == str(tmp_path / 'skills/check/SKILL.md')
    assert resolve_skill_path('~/skills/check/SKILL.md', {}, '/other').endswith('/skills/check/SKILL.md')
    assert '/other/~' not in resolve_skill_path('~/skills/check/SKILL.md', {}, '/other')


def test_parallel_and_assigned_wrappers_preserve_individual_results():
    row = {'tool_name': 'functions.exec', 'input_preview_redacted':
           'text(await Promise.allSettled([tools.exec_command({cmd:"pytest"}),tools.future_tool({}),]));',
           'output_preview_redacted': '[{"status":"fulfilled","value":{"exit_code":0}},{"status":"rejected"}]'}
    assert [(c['tool_name'], c['status']) for c in tool_invocations(row)] == [
        ('exec_command', 'ok'), ('future_tool', 'error')]
    row['output_preview_redacted'] = '[{"status":"fulfilled","value":{"exit_code":0}}]'
    assert tool_invocations(row) == [row]
    row.update(input_preview_redacted='const response = await tools.new_tool({}); text(response);',
               output_preview_redacted='{"isError":false}')
    assert tool_invocations(row)[0]['tool_name'] == 'new_tool'


def test_split_skill_filename_still_counts_as_a_read():
    assert skill_read_paths({"command": "cat /tmp/SKI'LL'.md"}, "bash") == [("/tmp/SKILL.md", True)]
