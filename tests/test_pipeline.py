#!/usr/bin/env python3
# tests/test_pipeline.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Runtime regressions using real tasks/helpers and local provider stand-ins."""

import copy
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
VENV_BIN = Path(os.environ.get('DIB7_VENV_BIN', Path.home() / '.dib7/bin'))

def unwrap_pwsh_error(text):
    """Undo PowerShell's error layout: ANSI color, '|' gutters, line wrapping."""
    text = re.sub(r'\x1b\[[0-9;]*m', '', text)
    text = re.sub(r'^\s*\|', ' ', text, flags=re.MULTILINE)
    return ' '.join(text.split())

def tasks_file(name):
    return yaml.safe_load((ROOT / 'playbooks' / name).read_text())

@unittest.skipUnless((VENV_BIN / 'ansible-playbook').is_file(), 'requires project Ansible venv')
class AnsibleRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def run_tasks(self, tasks, variables, hosts='localhost', serial=None, env=None):
        play = {
            'hosts': 'all', 'gather_facts': False, 'strategy': 'linear',
            # The inline inventory loads no group_vars; vault_dir only
            # appears in messages, since include_vars is stripped.
            'vars': {'ansible_python_interpreter': sys.executable,
                     'vault_dir': 'vaults', **variables},
            'tasks': tasks,
        }
        if serial:
            play['serial'] = serial
        path = self.directory / 'test.yml'
        path.write_text(yaml.safe_dump([play], sort_keys=False))
        return subprocess.run(
            [str(VENV_BIN / 'ansible-playbook'), '-i', hosts + ',', '-c', 'local', str(path)],
            cwd=ROOT, text=True, capture_output=True, timeout=180, env=env,
        )

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_gcp_import_uses_and_removes_its_own_config_after_failure(self):
        caller_config = self.directory / 'existing-gcloud'
        caller_config.mkdir()
        credential = caller_config / 'credential'
        credential.write_text('existing service account')
        calls = self.directory / 'gcloud-calls'
        shim = self.directory / 'gcloud'
        shim.write_text('''#!/bin/bash
set -eu
printf '%s|%s\n' "$CLOUDSDK_CONFIG" "$*" >> "$TEST_GCLOUD_CALLS"
[[ -z $CLOUDSDK_ACTIVE_CONFIG_NAME ]]
[[ $1 == auth && $2 == activate-service-account ]]
''')
        shim.chmod(0o755)
        env = {**os.environ, 'PATH': f'{self.directory}:{os.environ["PATH"]}',
               'CLOUDSDK_CONFIG': str(caller_config), 'CLOUDSDK_ACTIVE_CONFIG_NAME': 'existing',
               'TEST_GCLOUD_CALLS': str(calls)}
        workflow = copy.deepcopy(tasks_file('import-qcow2-gcp.yml')[0]['tasks'][0])
        names = {'Create private workspace for gcloud configuration and credentials',
                 'Write service account key to temp file', 'Activate service account for gcloud commands',
                 'Check if Compute Image already exists'}
        workflow['block'] = [task for task in workflow['block'] if task['name'] in names]
        variables = {'service_account_key': '{}', 'image_name': 'test', 'gcp_project': 'test',
                     'gcs_bucket': 'test', 'qcow2_file': 'test.qcow2'}
        self.assert_success(self.run_tasks([workflow], variables, env=env))
        commands = [line.split('|', 1) for line in calls.read_text().splitlines()]
        self.assertEqual(len(commands), 2)
        self.assertTrue(commands[0][1].startswith('auth activate-service-account '))
        self.assertTrue(commands[1][1].startswith('compute images describe '))
        config = Path(commands[0][0])
        self.assertEqual(config, Path(commands[1][0]))
        self.assertNotEqual(config, caller_config)
        self.assertFalse(config.exists())
        self.assertEqual(credential.read_text(), 'existing service account')

    def test_standalone_template_import_updates_ova_catalog_before_deployment(self):
        vaults = self.directory / 'vaults'
        vaults.mkdir()
        (vaults / 'vsphere.yml').write_text('vcenter_hostname: example.test\nvcenter_username: test\nvcenter_password: test\n')
        ova = self.directory / 'test-base.ova'
        ova.write_text('new OVA')
        (self.directory / 'test-base.converted').write_text('build-b\n')
        digest = hashlib.sha1(ova.read_bytes()).hexdigest()
        catalog = self.directory / 'catalog.json'
        old_row = {'logical_name': 'test-base', 'provider': 'vsphere',
                   'artifact_id': ova.name, 'artifact_type': 'content_library_ova',
                   'version': 'build-a', 'architecture': 'amd64', 'boot_mode': 'uefi',
                   'source_build': 'test-base', 'status': 'published', 'ssh_username': 'test',
                   'scope': {'content_library': 'TestLibrary', 'vcenter': 'legacy'}}
        catalog.write_text(json.dumps({'schema_version': 1, 'images': [old_row]}))
        shim = self.directory / 'pwsh'
        shim.write_text('''#!/bin/bash
set -eu
case $1 in
    --version) exit 0 ;;
    */import-ova-vsphere.ps1)
        [[ $6 == -ExpectedOvaSha1 && $7 == "$TEST_OVA_SHA1" ]] ;;
    */import-ova-vsphere-template.ps1)
        [[ ${@: -3:1} == -UseExistingLibraryItem && ${@: -2:1} == -ExpectedOvaSha1 && ${@: -1} == "$TEST_OVA_SHA1" ]]
        [[ ${TEST_FAIL_TEMPLATE:-} != 1 ]] ;;
    *) exit 2 ;;
esac
''')
        shim.chmod(0o755)
        variables = {'ansible_python_interpreter': sys.executable, 'vault_dir': str(vaults),
                     'target_group': 'test', 'build_dir': str(self.directory), 'image_name': 'test-base',
                     'image_arch': 'amd64', 'image_boot_mode': 'uefi', 'image_ssh_username': 'test',
                     'ova_file': ova.name,
                     'convert_stamp_file': 'test-base.converted', 'image_catalog_path': str(catalog),
                     'vsphere_content_library': 'TestLibrary', 'vsphere_template_name': 'test-base.tmpl'}
        env = {**os.environ, 'PATH': f'{self.directory}:{os.environ["PATH"]}', 'TEST_OVA_SHA1': digest}
        inventory = yaml.safe_load((ROOT / 'hosts.yml').read_text())
        host = next(iter(inventory['all']['children']['ubuntu']['hosts']))
        command = [str(VENV_BIN / 'ansible-playbook'), '-i', 'hosts.yml', '-l', host, '-c', 'local',
                   '-e', json.dumps(variables)]
        failed = subprocess.run(command + ['playbooks/import-ova-vsphere-template.yml'], cwd=ROOT,
                                env={**env, 'TEST_FAIL_TEMPLATE': '1'}, text=True,
                                capture_output=True, timeout=60)
        self.assertNotEqual(failed.returncode, 0, failed.stdout + failed.stderr)
        self.assertIn('Convert the verified library OVA to a template', failed.stdout)
        rows = json.loads(catalog.read_text())['images']
        self.assertEqual(rows, [{**old_row, 'version': 'build-b', 'ova_sha1': digest}])

        # Recreation uses the library's recorded version even on a fresh controller.
        ova.unlink()
        recreated = subprocess.run(command + ['-e', 'run_id=recreate-c', 'playbooks/recreate-vsphere-template.yml'],
                                   cwd=ROOT, env=env, text=True, capture_output=True, timeout=60)
        self.assert_success(recreated)
        rows = json.loads(catalog.read_text())['images']
        self.assertEqual({row['artifact_type']: row['version'] for row in rows},
                         {'content_library_ova': 'build-b', 'content_library_template': 'build-b'})

    def test_legacy_aws_profile_and_account_survive_selection(self):
        # Supply synthetic vault data directly; never open a real vault.
        tasks = [task for task in tasks_file('tasks/select-aws-project.yml')
                 if 'ansible.builtin.include_vars' not in task]
        tasks.append({'ansible.builtin.assert': {'that': [
            "aws_profile == 'selected-profile'",
            "aws_account_id == '123456789012'",
            "aws_task_env.AWS_PROFILE == 'selected-profile'",
        ]}})
        for keys in [('aws_profile', 'aws_account_id'), ('profile', 'account_id')]:
            with self.subTest(keys=keys):
                variables = {
                    'aws_region': 'us-west-2', 's3_bucket': 'test-bucket',
                    'vmimport_role_name': 'vmimport',
                    keys[0]: 'selected-profile', keys[1]: '123456789012',
                }
                self.assert_success(self.run_tasks(tasks, variables))

    def test_aws_vault_keys_reach_modules_without_entering_task_environment(self):
        requests = []

        class S3Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def do_GET(self):
                requests.append(dict(self.headers))
                body = (b'<?xml version="1.0"?><ListBucketResult '
                        b'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                        b'<Name>test-bucket</Name><IsTruncated>false</IsTruncated>'
                        b'</ListBucketResult>')
                self.send_response(200)
                self.send_header('Content-Type', 'application/xml')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), S3Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        selection = [task for task in tasks_file('tasks/select-aws-project.yml')
                     if 'ansible.builtin.include_vars' not in task]
        block = next(task for task in tasks_file('import-ova-aws.yml')[0]['tasks']
                     if task.get('name') == 'Import OVA to AMI')
        probe = {'environment': block['environment'], 'module_defaults': block['module_defaults'],
                 'block': [
                     {'ansible.builtin.assert': {'that': [
                         "'AWS_ACCESS_KEY_ID' not in aws_task_env",
                         "'AWS_SECRET_ACCESS_KEY' not in aws_task_env",
                         "'AWS_SESSION_TOKEN' not in aws_task_env",
                     ]}},
                     {'amazon.aws.s3_object': {
                         'bucket': 'test-bucket', 'mode': 'list', 'region': 'us-west-2',
                         'endpoint_url': f'http://127.0.0.1:{server.server_port}',
                     }},
                 ]}
        credentials = self.directory / 'credentials'
        credentials.write_text('[selected-profile]\naws_access_key_id = PROFILEKEY\n'
                               'aws_secret_access_key = profile-secret\n')
        base = {'aws_region': 'us-west-2', 's3_bucket': 'test-bucket',
                'vmimport_role_name': 'vmimport'}
        cases = [
            ({'aws_access_key_id': 'TESTACCESSKEY', 'aws_secret_access_key': 'test-secret',
              'aws_session_token': 'test-token'}, {}, 'TESTACCESSKEY', 'test-token'),
            ({'aws_session_token': 'test-token'},
             {'AWS_ACCESS_KEY_ID': 'ENVACCESSKEY', 'AWS_SECRET_ACCESS_KEY': 'env-secret'},
             'ENVACCESSKEY', 'test-token'),
            ({'aws_profile': 'selected-profile', 'aws_session_token': 'unused-token'},
             {'AWS_SHARED_CREDENTIALS_FILE': str(credentials)}, 'PROFILEKEY', None),
        ]
        for variables, extra_env, key, token in cases:
            with self.subTest(key=key):
                env = {name: value for name, value in os.environ.items() if not name.startswith('AWS_')}
                env.update({'AWS_EC2_METADATA_DISABLED': 'true', 'AWS_MAX_ATTEMPTS': '1', **extra_env})
                requests.clear()
                self.assert_success(self.run_tasks(selection + [probe], {**base, **variables}, env=env))
                self.assertTrue(requests)
                self.assertIn(f'Credential={key}/', requests[0]['Authorization'])
                self.assertEqual(requests[0].get('X-Amz-Security-Token'), token)

    def test_gcp_unsupported_import_command_does_not_delete_existing_image(self):
        calls = self.directory / 'gcloud-calls'
        shim = self.directory / 'gcloud'
        shim.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> "$TEST_GCLOUD_CALLS"
case "$*" in
    "compute images describe "*) exit 0 ;;
    "compute migration image-imports describe "*) echo 'unknown command' >&2; exit 2 ;;
    *) exit 0 ;;
esac
''')
        shim.chmod(0o755)
        workflow = copy.deepcopy(tasks_file('import-qcow2-gcp.yml')[0]['tasks'][0])
        names = {'Check if Compute Image already exists', 'Check for stale import job',
                 'Delete existing image if it exists'}
        workflow['block'] = [task for task in workflow['block'] if task['name'] in names]
        workflow.pop('always')
        env = {**os.environ, 'PATH': f'{self.directory}:{os.environ["PATH"]}',
               'TEST_GCLOUD_CALLS': str(calls)}
        variables = {'image_name': 'test', 'gcp_project': 'test', 'gcs_bucket': 'test',
                     'qcow2_file': 'test.qcow2', 'gcp_import_location': 'us-central1',
                     'gcp_replace_existing_image': True}
        result = self.run_tasks([workflow], variables, env=env)
        self.assert_success(result)  # The import's rescue records the failure.
        self.assertIn('Check for stale import job', result.stdout)
        self.assertNotIn('compute images delete', calls.read_text())

    def azure_selection_tasks(self, *assertions):
        # Supply synthetic vault data directly; never open a real vault.
        tasks = [task for task in tasks_file('tasks/select-azure-project.yml')
                 if 'ansible.builtin.include_vars' not in task]
        if assertions:
            tasks.append({'ansible.builtin.assert': {'that': list(assertions)}})
        return tasks

    def azure_project(self, subscription_id, **updates):
        project = {
            'tenant_id': 'tenant', 'subscription_id': subscription_id,
            'client_id': 'client', 'client_secret': 'secret',
            'resource_group': 'rg-test', 'location': 'westus2',
            'storage_account': 'dib7test',
        }
        project.update(updates)
        return project

    def test_azure_selection_by_subscription_builds_module_credentials(self):
        tasks = self.azure_selection_tasks(
            "azure_target_project_name == 'second'",
            "azure_resource_group == 'rg-second'",
            "azure_storage_container == 'dib7-images'",
            "azure_module_defaults.auth_source == 'auto'",
            "azure_module_defaults.subscription_id == 'sub-2'",
            "azure_module_defaults.tenant == 'tenant'",
            "azure_module_defaults.client_id == 'client'",
            "azure_module_defaults.secret == 'secret'",
        )
        variables = {
            'azure_storage_container': 'dib7-images',
            'azure_target_project': 'sub-2',
            'azure_projects': {
                'first': self.azure_project('sub-1'),
                'second': self.azure_project('sub-2', resource_group='rg-second'),
            },
        }
        self.assert_success(self.run_tasks(tasks, variables))

    def test_azure_selection_rejects_ambiguous_unknown_and_invalid_targets(self):
        two = {'first': self.azure_project('sub-1'), 'second': self.azure_project('sub-2')}
        # The configuration assert is no_log, so its failure is reported as
        # censored output rather than by fail_msg; match on the task name.
        cases = {
            'ambiguous': ({'azure_projects': two}, 'No Azure project selected'),
            'unknown': ({'azure_projects': two, 'azure_target_project': 'sub-9'},
                        'matches no vault key'),
            'bad storage name': ({'azure_projects': {
                'only': self.azure_project('sub-1', storage_account='Not_Valid')}},
                'Validate the selected Azure project configuration'),
            'missing secret': ({'azure_projects': {
                'only': self.azure_project('sub-1', client_secret='')}},
                'Validate the selected Azure project configuration'),
        }
        for name, (variables, expected) in cases.items():
            with self.subTest(name):
                result = self.run_tasks(self.azure_selection_tasks(),
                                        {'azure_storage_container': 'c', **variables})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                failed_at = result.stdout[result.stdout.rfind('TASK ['):]
                self.assertIn(expected, failed_at, result.stdout)
                self.assertNotIn("'secret'", result.stdout)

    def test_stage_failure_summary_names_hosts_that_never_set_success(self):
        # A rescued host usually never sets stage_succeeded at all. The summary
        # used to crash on that missing attribute instead of reporting it.
        report = self.directory / 'report.yml'
        report.write_text(yaml.safe_dump([
            {'hosts': 'all', 'gather_facts': False, 'tasks': [
                {'ansible.builtin.set_fact': {'stage_succeeded': True},
                 'when': "inventory_hostname == 'good'"},
                {'ansible.builtin.set_fact': {'stage_error': 'simulated import error'},
                 'when': "inventory_hostname == 'rescued'"},
            ]},
            {'hosts': 'all', 'gather_facts': False, 'tasks': [
                {'ansible.builtin.include_tasks': str(ROOT / 'playbooks/tasks/fail-if-stage-failed.yml'),
                 'vars': {'stage_name': 'probe'}},
            ]},
        ], sort_keys=False))
        result = subprocess.run(
            [str(VENV_BIN / 'ansible-playbook'), '-i', 'good,rescued,skipped,', '-c', 'local',
             '-e', 'ansible_python_interpreter=' + sys.executable, str(report)],
            cwd=ROOT, text=True, capture_output=True, timeout=180,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn('has no attribute', result.stdout)
        self.assertIn('probe failed for 2 of', result.stdout)
        self.assertIn('rescued: simulated import error', result.stdout)
        self.assertIn('skipped: see log', result.stdout)
        self.assertNotIn('good:', result.stdout)
        # The recap blames the hosts that failed, not the first host listed.
        self.assertRegex(result.stdout, r'good\s+:.*failed=0')
        self.assertRegex(result.stdout, r'rescued\s+:.*failed=1')
        self.assertRegex(result.stdout, r'skipped\s+:.*failed=1')

    def test_failed_aws_import_finalizer_allows_next_serial_host(self):
        tasks = tasks_file('import-ova-aws.yml')[0]['tasks']
        finalizer = next(task['always'] for task in tasks if 'always' in task)
        result = self.run_tasks([
            {'block': [{'ansible.builtin.fail': {'msg': 'simulated API failure'},
                        'register': 'import_task'}],
             'rescue': [{'ansible.builtin.debug': {'msg': 'failure recorded'}}],
             'always': finalizer},
            {'ansible.builtin.copy': {
                'dest': str(self.directory / '{{ inventory_hostname }}.reached'),
                'content': 'reached next task', 'mode': '0600',
            }},
        ], {}, hosts='first,second', serial=1)
        self.assert_success(result)
        for host in ['first', 'second']:
            self.assertTrue((self.directory / (host + '.reached')).exists())

    def test_conversion_retry_replaces_partial_output_and_preserves_build_run(self):
        # Exercise the entire conversion block, including stamp verification,
        # template rendering, rescue, and cleanup. Fake external tools let us
        # deterministically fail after writing output without real disk images.
        tool_dir = self.directory / 'bin'
        tool_dir.mkdir()
        qemu = tool_dir / 'qemu-img'
        qemu.write_text(f'#!{sys.executable}\n' + '''import json, pathlib, sys
if sys.argv[1] == 'convert':
    pathlib.Path(sys.argv[-1]).write_text('incomplete')
    if pathlib.Path('fail-conversion').exists():
        sys.exit(1)
    pathlib.Path(sys.argv[-1]).write_text(pathlib.Path(sys.argv[-2]).read_text())
else:
    print(json.dumps({'virtual-size': 33554432}))
''')
        qemu.chmod(0o755)
        ovf = tool_dir / 'ovftool'
        ovf.write_text(f'#!{sys.executable}\nimport pathlib, sys\npathlib.Path(sys.argv[-1]).write_text("ova")\n')
        ovf.chmod(0o755)
        variables = yaml.safe_load((ROOT / 'group_vars/all/main.yml').read_text())
        variables.update(yaml.safe_load((ROOT / 'group_vars/ubuntu/main.yml').read_text()))
        variables.update({'build_dir': str(self.directory), 'image_name': 'test-base'})
        (self.directory / 'test-base.built').write_text('1790000000\n')
        (self.directory / 'test-base.qcow2').write_text('complete disk contents')
        vmdk = self.directory / 'test-base.vmdk'
        vmdk.write_text('legacy partial disk')
        os.utime(vmdk, (2000000000, 2000000000))
        block = copy.deepcopy(tasks_file('convert-qcow2-to-ova.yml')[0]['tasks'][1])
        block['environment'] = {'PATH': str(tool_dir) + os.pathsep + os.environ['PATH']}
        for task in block['block']:
            if 'ansible.builtin.include_tasks' in task:
                task['ansible.builtin.include_tasks'] = str(ROOT / 'playbooks' / task['ansible.builtin.include_tasks'])
            if 'ansible.builtin.template' in task:
                task['ansible.builtin.template']['src'] = str(ROOT / 'templates/ovf-file.j2')
            # No backoff is needed for deterministic tool failures in tests.
            if 'retries' in task:
                task['retries'] = 0
                task['delay'] = 0
        failure = self.directory / 'fail-conversion'
        failure.touch()
        self.assert_success(self.run_tasks([block], variables))  # rescued failure
        self.assertEqual(vmdk.read_text(), 'legacy partial disk')
        self.assertFalse((self.directory / 'test-base.converted').exists())
        self.assertFalse((self.directory / '.test-base.vmdk.partial').exists())
        failure.unlink()
        self.assert_success(self.run_tasks([block], variables))
        self.assertEqual(vmdk.read_text(), 'complete disk contents')
        self.assertEqual((self.directory / 'test-base.converted').read_text(), '1790000000\n')
        self.assertFalse((self.directory / '.test-base.vmdk.partial').exists())

    def test_build_refuses_a_missing_or_disabled_sshd_hook(self):
        tasks = tasks_file('build-qcow2.yml')[0]['tasks'][1]['block'][:2]
        self.assertIn('10-sshd', tasks[0]['ansible.builtin.stat']['path'])
        hook = self.directory / 'elements/custom-test/finalise.d/10-sshd'
        variables = {'elements_path': f"{self.directory}/other:{self.directory}/elements",
                     'elements_custom': 'custom-test', 'image_ssh_password_auth': False}
        for mode, password_auth, allowed in [
            (None, False, False), (None, True, True), (0o644, False, False), (0o755, False, True),
        ]:
            with self.subTest(mode=mode, password_auth=password_auth):
                if mode is not None:
                    hook.parent.mkdir(parents=True, exist_ok=True)
                    hook.touch()
                    hook.chmod(mode)
                result = self.run_tasks(tasks, {**variables, 'image_ssh_password_auth': password_auth})
                if allowed:
                    self.assert_success(result)
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('finalise.d/10-sshd', result.stdout)

    def test_build_uses_temporary_image_cache_and_removes_it_on_success(self):
        fake_venv = self.directory / 'venv/bin'
        fake_venv.mkdir(parents=True)
        fake_home = self.directory / 'home'
        fake_home.mkdir()
        build_dir = self.directory / 'builds'
        build_dir.mkdir()
        cache_record = self.directory / 'cache-path'
        fail_marker = self.directory / 'fail-dib'
        fake_dib = fake_venv / 'disk-image-create'
        fake_dib.write_text('''#!/bin/bash
set -eu
cli_cache=""
while [ "$#" -gt 0 ]; do
    if [ "$1" = "--image-cache" ]; then
        cli_cache="$2"
        shift 2
        continue
    fi
    shift
done
[ -n "$cli_cache" ]
[ "$cli_cache" = "$DIB_IMAGE_CACHE" ]
[ -d "$DIB_IMAGE_CACHE" ]
printf '%s\n' "$DIB_IMAGE_CACHE" > "$TEST_CACHE_RECORD"
touch "$DIB_IMAGE_CACHE/CentOS-Stream-GenericCloud-10-latest.x86_64.qcow2"
if [ -e "$TEST_FAIL_MARKER" ]; then
    echo "simulated failure" >&2
    exit 1
fi
''')
        fake_dib.chmod(0o755)
        workflow = copy.deepcopy(tasks_file('build-qcow2.yml')[0]['tasks'][1])
        keep = {'Create temporary DIB image cache directory',
                'Execute disk-image-create to build image',
                'Fail if disk-image-create failed',
                'Remove temporary DIB image cache directory',
                'Mark the build successful'}
        workflow['block'] = [task for task in workflow['block'] if task['name'] in keep]
        remove_task = next(t for t in workflow['block'] if t['name'] == 'Remove temporary DIB image cache directory')
        self.assertTrue(remove_task.pop('become', False))
        # The playbook's command sets PATH using playbook_dir/../libexec/dib-build.
        # In the synthetic play file under self.directory, pass the real vars.
        variables = {
            'venv_bin': str(fake_venv), 'path': os.environ['PATH'],
            'build_dir': str(build_dir), 'image_name': 'centos10s-base',
            'image_arch': 'amd64', 'image_type': 'qcow2', 'image_size': '35',
            'elements_base': 'centos', 'elements_custom': 'custom-centos',
            'elements_path': '../elements', 'dib_release': '10-stream',
            'dib_block_device': 'gpt', 'dib_block_device_config': '',
            'dib_openssh_server_hardening': '0', 'image_ssh_password_auth': False,
            'dib_bootloader_default_cmdline': '', 'dpkg_opts': '',
            'debian_frontend': 'noninteractive', 'needrestart_mode': 'a',
        }
        env = {**os.environ, 'HOME': str(fake_home),
               'DIB_IMAGE_CACHE': str(fake_home / '.cache/image-create'),
               'TEST_CACHE_RECORD': str(cache_record),
               'TEST_FAIL_MARKER': str(fail_marker)}
        # Failed build: never touches ~/.cache/image-create; preserves temp cache for inspection.
        fail_marker.touch()
        self.assert_success(self.run_tasks([workflow], variables, env=env))
        failed_cache = Path(cache_record.read_text().strip())
        self.assertEqual(failed_cache.parent, build_dir)
        self.assertTrue(failed_cache.name.startswith('.dib-image-cache.'))
        self.assertTrue(failed_cache.is_dir())
        self.assertFalse((fake_home / '.cache/image-create').exists())
        # Successful build: never touches ~/.cache/image-create; deletes its temp cache.
        fail_marker.unlink()
        self.assert_success(self.run_tasks([workflow], variables, env=env))
        succeeded_cache = Path(cache_record.read_text().strip())
        self.assertEqual(succeeded_cache.parent, build_dir)
        self.assertTrue(succeeded_cache.name.startswith('.dib-image-cache.'))
        self.assertNotEqual(succeeded_cache, failed_cache)
        self.assertFalse(succeeded_cache.exists())
        self.assertFalse((fake_home / '.cache/image-create').exists())

@unittest.skipUnless((VENV_BIN / 'ansible').is_file(), 'requires project Ansible venv')
class ModuleInterpreterTests(unittest.TestCase):
    def test_modules_run_with_the_venv_python(self):
        """The cloud modules need SDKs that only the venv is sure to have."""
        result = subprocess.run(
            [str(VENV_BIN / 'ansible'), '-i', 'hosts.yml', 'ubuntu24045',
             '-m', 'ansible.builtin.setup', '-a', 'gather_subset=!all,!min,python'],
            cwd=ROOT, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, rf'"?executable"?: "?{re.escape(str(VENV_BIN))}/python')

class SudoWrapperTests(unittest.TestCase):
    def run_wrapper(self, *arguments):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'sudo'
            fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
            fake.chmod(0o755)
            script = (ROOT / 'libexec/dib-build/sudo').read_text().replace('/usr/bin/sudo', str(fake))
            env = {'PATH': '/usr/bin:/bin', 'USER': 'builder', 'LOGNAME': 'builder', 'MAIL': '/m',
                   'SUDO_USER': 'x', 'DIB_RELEASE': 'noble', 'TMP_MOUNT_PATH': '/mnt'}
            result = subprocess.run(['bash', '-c', script, 'sudo', *arguments], env=env, text=True,
                                    capture_output=True, timeout=30, check=True)
        return result.stdout.splitlines()

    def test_build_variables_pass_but_the_caller_identity_and_path_do_not(self):
        preserved, *command = self.run_wrapper('-E', 'chroot', '/mnt', 'a b')
        names = set(preserved.removeprefix('--preserve-env=').split(','))
        self.assertLessEqual({'DIB_RELEASE', 'TMP_MOUNT_PATH'}, names)
        self.assertTrue(names.isdisjoint({'USER', 'LOGNAME', 'MAIL', 'PATH', 'SUDO_USER'}), names)
        self.assertEqual(command, ['chroot', '/mnt', 'a b'])

    def test_other_calls_pass_through(self):
        self.assertEqual(self.run_wrapper('-n', 'true'), ['-n', 'true'])

class PackageHookRegressionTests(unittest.TestCase):
    def test_required_packages_fail_build_and_optional_failures_do_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            install = '''#!/bin/bash
case " $* " in
    *" install "*)
        if [[ -n ${TEST_OPTIONAL_FAILURE:-} && " $* " == *" $TEST_OPTIONAL_FAILURE "* ]]; then
            exit 1
        fi ;;
esac
exit 0
'''
            query = '''#!/bin/bash
pkg=${@: -1}
if [[ $pkg == ${TEST_MISSING_PACKAGE:-} ]]; then
    exit 1
fi
[[ ${0##*/} != dpkg-query ]] || printf installed
'''
            for command, script in [('apt-get', install), ('dnf', install),
                                    ('dpkg-query', query), ('rpm', query)]:
                path = directory / command
                path.write_text(script)
                path.chmod(0o755)
            for distro in ('centos', 'debian', 'fedora', 'rocky', 'ubuntu'):
                hook = ROOT / 'elements' / f'custom-{distro}' / 'install.d/10-packages'
                optional = 'apt-utils' if distro in ('debian', 'ubuntu') else 'dnf-utils'
                for missing, optional_failure, expected in [('', '', 0),
                                                             ('', optional, 0),
                                                             ('cloud-init', '', 1)]:
                    with self.subTest(distro=distro, missing=missing, optional=optional_failure):
                        env = {**os.environ, 'PATH': f'{directory}:/usr/bin:/bin',
                               'DPKG_OPTS': '', 'TEST_MISSING_PACKAGE': missing,
                               'TEST_OPTIONAL_FAILURE': optional_failure}
                        result = subprocess.run(['bash', str(hook)], env=env, text=True,
                                                capture_output=True, timeout=30)
                        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                        if missing:
                            self.assertIn('required packages not installed: cloud-init', result.stderr)
                        if optional_failure:
                            self.assertIn('WARNING: could not install:', result.stderr)

    def test_extra_packages_require_chrony(self):
        hooks = [ROOT / 'elements' / f'custom-{distro}' / 'post-install.d/10-packages'
                 for distro in ('debian', 'ubuntu')]
        # The public checkout intentionally excludes these site-specific hooks.
        if not any(hook.exists() for hook in hooks):
            self.skipTest('site-specific package hooks are not included in this checkout')
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for command, script in [('apt-get', 'exit 0'), ('dpkg-query', 'exit 1')]:
                path = directory / command
                path.write_text(f'#!/bin/bash\n{script}\n')
                path.chmod(0o755)
            for hook in hooks:
                self.assertTrue(hook.is_file(), f'missing package hook: {hook}')
                env = {**os.environ, 'PATH': f'{directory}:/usr/bin:/bin',
                       'DIB_RELEASE': 'bookworm'}
                result = subprocess.run(['bash', str(hook)], env=env, text=True,
                                        capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('required package not installed: chrony', result.stderr)

class SshPasswordAuthTests(unittest.TestCase):
    """The bootstrap passwords are public, so images must refuse them over SSH."""

    DISTROS = ('centos', 'debian', 'fedora', 'rocky', 'ubuntu')
    HOOKS = ('post-install.d/80-cloud-config', 'finalise.d/10-sshd')

    def run_hooks(self, distro, root, value):
        """Run the real hooks with /etc redirected into a scratch directory."""
        env = {key: item for key, item in os.environ.items() if key != 'DIB7_SSH_PASSWORD_AUTH'}
        if value is not None:
            env['DIB7_SSH_PASSWORD_AUTH'] = value
        for name in self.HOOKS:
            script = (ROOT / 'elements' / f'custom-{distro}' / name).read_text()
            # Only the Ubuntu hook goes on to enable units; that needs a chroot.
            script = script.split('# Sat Jun ')[0].replace('/etc/', f'{root}/etc/')
            result = subprocess.run(['bash', '-c', script], env=env, text=True,
                                    capture_output=True, timeout=30)
            if result.returncode:
                break
        return result

    def scratch(self, tmp, include=True):
        root = Path(tmp)
        (root / 'etc/ssh/sshd_config.d').mkdir(parents=True)
        lines = [f'Include {root}/etc/ssh/sshd_config.d/*.conf'] if include else []
        lines += ['#PermitRootLogin prohibit-password', 'UsePAM yes']
        (root / 'etc/ssh/sshd_config').write_text('\n'.join(lines) + '\n')
        return root

    def effective(self, root):
        sshd = shutil.which('sshd', path=f"{os.environ['PATH']}:/usr/sbin")
        if not sshd or not shutil.which('ssh-keygen'):
            self.skipTest('requires sshd and ssh-keygen')
        key = root / 'hostkey'
        if not key.exists():
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
        result = subprocess.run([sshd, '-T', '-f', str(root / 'etc/ssh/sshd_config'), '-h', str(key)],
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        settings = dict(line.split(' ', 1) for line in result.stdout.splitlines() if ' ' in line)
        # Older OpenSSH releases print this value under its former name.
        if settings.get('permitrootlogin') == 'without-password':
            settings['permitrootlogin'] = 'prohibit-password'
        return settings

    def test_ssh_passwords_are_off_unless_requested(self):
        for distro in self.DISTROS:
            for value, allowed in [(None, False), ('0', False), ('1', True)]:
                with self.subTest(distro=distro, value=value), tempfile.TemporaryDirectory() as tmp:
                    root = self.scratch(tmp)
                    result = self.run_hooks(distro, root, value)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    cloud = yaml.safe_load(
                        (root / 'etc/cloud/cloud.cfg.d/80-cloud-config.cfg').read_text())
                    self.assertIs(cloud['ssh_pwauth'], allowed)
                    sshd = self.effective(root)
                    self.assertEqual(sshd['passwordauthentication'], 'yes' if allowed else 'no')
                    self.assertEqual(sshd['permitrootlogin'],
                                     'yes' if allowed else 'prohibit-password')
                    if not allowed:
                        self.assertEqual(sshd['kbdinteractiveauthentication'], 'no')

    def test_user_data_can_enable_passwords_but_not_for_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.scratch(tmp)
            self.assertEqual(self.run_hooks('ubuntu', root, '0').returncode, 0)
            (root / 'etc/ssh/sshd_config.d/50-cloud-init.conf').write_text('PasswordAuthentication yes\n')
            sshd = self.effective(root)
            self.assertEqual(sshd['passwordauthentication'], 'yes')
            self.assertEqual(sshd['permitrootlogin'], 'prohibit-password')

    def test_build_fails_when_sshd_would_ignore_the_setting(self):
        for distro in self.DISTROS:
            with self.subTest(distro=distro), tempfile.TemporaryDirectory() as tmp:
                result = self.run_hooks(distro, self.scratch(tmp, include=False), '0')
                self.assertEqual(result.returncode, 1)
                self.assertIn('does not include sshd_config.d', result.stderr)

class BuildHostCheckTests(unittest.TestCase):
    TOOLS = ('qemu-img', 'kpartx', 'debootstrap', 'parted', 'mkfs.vfat', 'sgdisk',
             'mksquashfs', 'guestfish', 'lvcreate')

    def check(self, *options, created=None, core=None, absent=(), trailing_slash=False):
        """Run the check against a stand-in venv, with only stand-in tools on the path."""
        pins = dict(re.findall(r'^([\w.-]+)==(\S+)', (ROOT / 'requirements.txt').read_text(), re.MULTILINE))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv, tools = root / 'venv', root / 'tools'
            (venv / 'bin').mkdir(parents=True)
            tools.mkdir()
            packages = venv / 'packages'
            for name, version in (('ansible-core', core or pins['ansible-core']),
                                  ('diskimage-builder', pins['diskimage-builder'])):
                info = packages / f'{name.replace("-", "_")}-{version}.dist-info'
                info.mkdir(parents=True)
                (info / 'METADATA').write_text(f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n')
            (venv / 'pyvenv.cfg').write_text(
                f'version = {created or "%d.%d" % sys.version_info[:2]}.1\n')
            python = venv / 'bin/python3'
            python.write_text(f'#!/bin/bash\nPYTHONPATH={packages} exec {sys.executable} -S "$@"\n')
            python.chmod(0o755)
            for name in set(self.TOOLS) - set(absent):
                (tools / name).write_text('#!/bin/bash\n')
                (tools / name).chmod(0o755)
            for name in ('bash', 'dirname'):
                (tools / name).symlink_to(shutil.which(name))
            # Without this, tools installed on the test machine would be found.
            script = (ROOT / 'bin/check-build-host.sh').read_text()
            self.assertIn(':/usr/sbin:/sbin"', script)
            (root / 'bin').mkdir()
            copy_path = root / 'bin/check-build-host.sh'
            copy_path.write_text(script.replace(':/usr/sbin:/sbin"', '"'))
            shutil.copy(ROOT / 'requirements.txt', root)
            venv_bin = f"{venv / 'bin'}/" if trailing_slash else str(venv / 'bin')
            return subprocess.run(['bash', str(copy_path), *options], text=True, capture_output=True, timeout=30,
                                  env={'PATH': str(tools), 'HOME': tmp, 'DIB7_VENV_BIN': venv_bin})

    def test_a_ready_machine_passes_quietly(self):
        result = self.check()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))

    def test_every_problem_is_reported_at_once(self):
        result = self.check(created='3.9', absent=('kpartx', 'mkfs.vfat'))
        self.assertEqual(result.returncode, 1)
        self.assertIn('was created for Python 3.9', result.stderr)
        self.assertIn('sudo apt install -y kpartx dosfstools\n', result.stderr)

    def test_trailing_slash_in_venv_bin_still_checks_python_version(self):
        result = self.check('--venv', created='3.9', trailing_slash=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('was created for Python 3.9', result.stderr)

    def test_an_outdated_ansible_is_refused(self):
        result = self.check(core='2.18.18')
        self.assertEqual(result.returncode, 1)
        self.assertIn('(found 2.18.18)', result.stderr)

    def test_venv_option_skips_system_packages(self):
        self.assertEqual(self.check('--venv', absent=self.TOOLS).returncode, 0)

    def test_build_checks_before_it_removes_the_stamps(self):
        names = [task['name'] for task in tasks_file('build-qcow2.yml')[0]['tasks'][1]['block']]
        self.assertLess(names.index('Check that this machine can build images'),
                        names.index("Remove the previous build's stamps"))

class CleanupRegressionTests(unittest.TestCase):
    def test_volume_group_and_detach_require_owned_backing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stubs = {'pgrep': 'exit 1', 'mount': 'exit 0', 'dmsetup': 'exit 0',
                     'losetup': 'printf "%s\\n" "$TEST_LOOPS"',
                     'pvs': 'printf "%s\\n" "$TEST_PVS"'}
            for program, body in stubs.items():
                stub = root / program
                stub.write_text(f'#!/bin/sh\n{body}\n')
                stub.chmod(0o755)
            for pvs, should_remove in [('/dev/loop1p2|vg1', True),
                                       ('/dev/loop2p2|vg1', False),
                                       ('/dev/loop1p2|vg1\n/dev/loop2p2|vg1', False),
                                       ('/dev/loop1p2|another-group', False)]:
                with self.subTest(pvs=pvs):
                    env = {**os.environ, 'PATH': f'{tmp}:/usr/bin:/bin',
                           'DIB_BUILD_DIR': str(root / 'builds'), 'DIB_TMP_DIR': str(root / 'dib_'),
                           'TEST_LOOPS': f'/dev/loop1 {root}/builds/disk\n/dev/loop2 {root}/other/disk',
                           'TEST_PVS': pvs}
                    result = subprocess.run(['bash', str(ROOT / 'bin/cleanup-dib-build.sh'), '--dry-run'],
                                            env=env, capture_output=True, text=True, timeout=30)
                    blocked = '/dev/loop1' in pvs and not should_remove
                    self.assertEqual(result.returncode, int(blocked), result.stdout + result.stderr)
                    self.assertEqual('vgremove' in result.stdout, should_remove)
                    self.assertNotIn('/dev/loop2', result.stdout)
                    if '/dev/loop1' in pvs:
                        self.assertEqual('losetup -d /dev/loop1' in result.stdout, should_remove)

    def test_failed_inventory_probes_warn_instead_of_aborting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # pvs lists what it can and exits non-zero, as it does for an
            # unrelated VG with a missing PV or when run without root.
            stubs = {'pgrep': 'exit 1', 'mount': 'exit 0', 'dmsetup': 'exit 0', 'vgs': 'exit 5',
                     'losetup': 'printf "%s\\n" "$TEST_LOOPS"',
                     'pvs': 'printf "/dev/loop1p2|vg1\\n[unknown]|other\\n"; exit 5'}
            for program, body in stubs.items():
                stub = root / program
                stub.write_text(f'#!/bin/sh\n{body}\n')
                stub.chmod(0o755)
            env = {**os.environ, 'PATH': f'{tmp}:/usr/bin:/bin',
                   'DIB_BUILD_DIR': str(root / 'builds'), 'DIB_TMP_DIR': str(root / 'dib_'),
                   'TEST_LOOPS': f'/dev/loop1 {root}/builds/disk'}
            result = subprocess.run(['bash', str(ROOT / 'bin/cleanup-dib-build.sh'), '--dry-run'],
                                    env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("warning: 'pvs", result.stderr)
            self.assertIn('vgremove -f vg1', result.stdout)
            self.assertIn('losetup -d /dev/loop1', result.stdout)

    def test_cleanup_removes_leftover_image_cache_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builds = root / 'builds'
            stale_cache = builds / '.dib-image-cache.stale123'
            (stale_cache / 'yum').mkdir(parents=True)
            (stale_cache / 'yum/cache.solv').write_text('cached')
            keep_dir = builds / 'centos10s-base.d'
            keep_dir.mkdir()
            keep_file = builds / 'centos10s-base.qcow2'
            keep_file.write_text('image')
            stubs = {'pgrep': 'exit 1', 'mount': 'exit 0', 'dmsetup': 'exit 0',
                     'vgs': 'exit 5', 'losetup': 'exit 0', 'pvs': 'exit 0'}
            for program, body in stubs.items():
                stub = root / program
                stub.write_text(f'#!/bin/sh\n{body}\n')
                stub.chmod(0o755)
            env = {**os.environ, 'PATH': f'{tmp}:/usr/bin:/bin',
                   'DIB_BUILD_DIR': str(builds), 'DIB_TMP_DIR': str(root / 'dib_')}
            dry = subprocess.run(['bash', str(ROOT / 'bin/cleanup-dib-build.sh'), '--dry-run'],
                                 env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertIn(r'.dib-image-cache.\*', dry.stdout)
            self.assertTrue(stale_cache.is_dir())
            real = subprocess.run(['bash', str(ROOT / 'bin/cleanup-dib-build.sh')],
                                  env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(real.returncode, 0, real.stdout + real.stderr)
            self.assertFalse(stale_cache.exists())
            self.assertTrue(keep_dir.is_dir())
            self.assertTrue(keep_file.is_file())

@unittest.skipUnless((VENV_BIN / 'ansible-playbook').is_file(), 'requires project Ansible venv')
@unittest.skipUnless((ROOT / 'local/aws-targets.sh').is_file(), 'requires private AWS wrappers')
class AwsWrapperRegressionTests(unittest.TestCase):
    def test_aws_target_selection_distinguishes_empty_matches_from_errors(self):
        for limit, expected in [('fedora', 1), ('ubuntu', 0), ('no-such-dib7-host', 2)]:
            with self.subTest(limit=limit):
                env = {**os.environ, 'AWS_LIMIT': limit,
                       'ANSIBLE_PLAYBOOK': str(VENV_BIN / 'ansible-playbook')}
                result = subprocess.run(['bash', '-c', 'source local/aws-targets.sh; aws_target_status'],
                                        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                self.assertEqual('skipped' in result.stdout, expected == 1)

@unittest.skipUnless(shutil.which('pwsh'), 'requires PowerShell')
class VsphereRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.ova = Path(self.temporary.name) / 'test.ova'
        self.ova.write_text('test image')
        self.marker = Path(str(self.ova) + '.imported')
        self.uploads = Path(str(self.ova) + '.uploads')

    def run_helper(self, script, server='vc-a.example', fail_at='', existing=False, options=()):
        command = ['pwsh', '-NoProfile', '-NonInteractive', '-File',
                   str(ROOT / 'tests/vsphere-mocks.ps1'), '-Script', str(ROOT / 'bin' / script),
                   '-Ova', str(self.ova), '-Server', server, '-FailAt', fail_at]
        if existing:
            command.append('-Existing')
        command.extend(options)
        return subprocess.run(command, text=True, capture_output=True, timeout=60)

    def test_upload_errors_fail_without_writing_marker(self):
        for script in ['import-ova-vsphere.ps1', 'import-ova-vsphere-template.ps1']:
            with self.subTest(script=script):
                result = self.run_helper(script, fail_at='upload')
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertFalse(self.marker.exists())
                self.assertNotIn('Successfully imported OVA', result.stdout)
                self.assertNotIn('Successfully created vSphere template', result.stdout)

    def test_template_conversion_and_placement_errors_fail(self):
        for stage in ['template', 'placement']:
            with self.subTest(stage=stage):
                result = self.run_helper('import-ova-vsphere-template.ps1', fail_at=stage)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn('Successfully created vSphere template', result.stdout)

    def test_template_retry_only_deletes_owned_vm_in_target_folder(self):
        script = 'import-ova-vsphere-template.ps1'
        for collision, expected_rc, removed in [('other-folder', 0, False),
                                                 ('unrelated', 1, False),
                                                 ('owned', 0, True)]:
            with self.subTest(collision=collision):
                result = self.run_helper(script, options=['-VmCollision', collision])
                self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
                self.assertEqual('MOCK REMOVE' in result.stdout, removed)

    def test_staging_vm_is_removed_when_ownership_note_fails(self):
        result = self.run_helper('import-ova-vsphere-template.ps1', fail_at='notes', options=['-ExistingTemplate'])
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('MOCK REMOVE:', result.stdout)
        self.assertNotIn('MOCK REMOVE TEMPLATE', result.stdout)
        self.assertNotIn('Successfully created vSphere template', result.stdout)

    def test_existing_template_is_replaced_only_after_staging_vm_deploys(self):
        script = 'import-ova-vsphere-template.ps1'
        for stage, expected_rc in [('placement', 1), ('', 0)]:
            with self.subTest(stage=stage or 'success'):
                result = self.run_helper(script, fail_at=stage, options=['-ExistingTemplate'])
                self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
                self.assertEqual('MOCK REMOVE TEMPLATE: test-template' in result.stdout, expected_rc == 0)
                if expected_rc == 0:
                    self.assertIn('MOCK NEW VM: test-template-staging', result.stdout)
                    self.assertIn('MOCK TO TEMPLATE: test-template-staging -> test-template', result.stdout)
                    self.assertLess(result.stdout.index('MOCK NEW VM'),
                                    result.stdout.index('MOCK REMOVE TEMPLATE'))

    def test_catalog_import_fails_when_vcenter_drops_the_sha1(self):
        digest = hashlib.sha1(self.ova.read_bytes()).hexdigest()
        result = self.run_helper('import-ova-vsphere.ps1', options=['-ExpectedOvaSha1', digest, '-DropNotes'])
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('did not keep SHA1', unwrap_pwsh_error(result.stdout + result.stderr))
        self.assertFalse(self.marker.exists())

    def test_wrapped_pwsh_errors_are_matched(self):
        wrapped = ('\x1b[31;1m     | \x1b[31;1mOVA import: vCenter did not\x1b[0m\n'
                   '\x1b[31;1m\x1b[36;1m     | \x1b[31;1mkeep SHA1\x1b[0m\n')
        self.assertIn('did not keep SHA1', unwrap_pwsh_error(wrapped))

    def test_sha1_matches_anywhere_in_a_normalized_description(self):
        digest = hashlib.sha1(self.ova.read_bytes()).hexdigest()
        for description, expected_rc in [(f'Imported: {digest.upper()}\n test', 0),
                                          (f'{digest}0  test', 1)]:
            with self.subTest(description=description):
                result = self.run_helper('import-ova-vsphere-template.ps1', existing=True,
                                         options=['-UseExistingLibraryItem', '-ExpectedOvaSha1', digest,
                                                  '-Description', description])
                self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)

    def test_catalog_checksum_is_verified_before_template_deployment(self):
        digest = hashlib.sha1(self.ova.read_bytes()).hexdigest()
        for remote_digest, expected_rc in [('0' * 40, 1), (digest, 0)]:
            with self.subTest(remote_digest=remote_digest):
                result = self.run_helper('import-ova-vsphere-template.ps1', existing=True,
                                         options=['-UseExistingLibraryItem', '-ExpectedOvaSha1', digest,
                                                  '-Description', f'{remote_digest}  test', '-VmCollision', 'owned'])
                self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
                self.assertEqual('MOCK REMOVE' in result.stdout, expected_rc == 0)

    def test_catalog_import_ignores_local_marker_for_mismatched_remote_content(self):
        digest = hashlib.sha1(self.ova.read_bytes()).hexdigest()
        self.marker.write_text(f'{digest}  vc-a.example  SharedLibrary')
        result = self.run_helper('import-ova-vsphere.ps1', existing=True,
                                 options=['-ExpectedOvaSha1', digest, '-Description', f'{"0" * 40}  test'])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.uploads.read_text().splitlines(), ['vc-a.example'])

    def test_markers_require_matching_vcenter_and_accept_same_target(self):
        digest = hashlib.sha1(self.ova.read_bytes()).hexdigest()
        for script in ['import-ova-vsphere.ps1', 'import-ova-vsphere-template.ps1']:
            for previous in [f'{digest}  SharedLibrary', f'{digest}  vc-a.example  SharedLibrary']:
                with self.subTest(script=script, previous=previous):
                    self.marker.write_text(previous)
                    self.uploads.unlink(missing_ok=True)
                    result = self.run_helper(script, server='vc-b.example', existing=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(self.uploads.read_text().splitlines(), ['vc-b.example'])
                    # With no remote description, the scoped marker still avoids
                    # another upload on the same vCenter and library.
                    result = self.run_helper(script, server='vc-b.example', existing=True)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(self.uploads.read_text().splitlines(), ['vc-b.example'])

if __name__ == '__main__':
    unittest.main()
