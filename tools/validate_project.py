from pathlib import Path
import ast
from jinja2 import Environment, FileSystemLoader
root=Path(__file__).resolve().parents[1]
ast.parse((root/'app.py').read_text(encoding='utf-8'))
env=Environment(loader=FileSystemLoader(root/'templates'))
files=list((root/'templates').glob('*.html'))
for f in files: env.get_template(f.name)
source=(root/'app.py').read_text(encoding='utf-8')
for table in ['users','activities','qr_tokens','attendance','external_participants','feedback']:
    assert f'dbo.{table}' in source, table
for route in ['/external/register/<token>','/scan/<token>','/admin/external','/admin/feedback','/admin/reports']:
    assert route in source, route
for f in files:
    s=f.read_text(encoding='utf-8')
    assert 'SVIMS' not in s and 'college_photo' not in s
print(f'CampusAttend validation PASSED: Python syntax OK; {len(files)} Jinja templates parsed; six entities and required workflows found; neutral branding verified.')
