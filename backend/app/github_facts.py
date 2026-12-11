"""Extract only facts that can be attributed to one immutable public file."""
import json
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib
from pathlib import PurePosixPath


def describe(path, content):
    name=PurePosixPath(path).name.lower()
    deps=[]
    description=''
    deployment=''
    try:
        if name=='package.json':
            data=json.loads(content)
            description=str(data.get('description',''))
            deps=list(data.get('dependencies',{}))[:16]
            deployment=json.dumps(data.get('engines',{})) if data.get('engines') else ''
        elif name in ('pyproject.toml','cargo.toml'):
            data=tomllib.loads(content)
            project=data.get('project',data.get('package',{}))
            description=str(project.get('description',''))
            deps=list(project.get('dependencies',data.get('dependencies',{})))[:16]
            deployment=str(project.get('requires-python',project.get('rust-version','')))
        elif name=='requirements.txt':
            deps=[v.group(1) for line in content.splitlines() if (v:=re.match(r'^([a-zA-Z][\w.-]*)',line))][:16]
        elif name=='dockerfile':
            deployment='；'.join(re.findall(r'^FROM\s+[^\n]+',content,re.M|re.I)[:4])
        else:
            description=next((line.strip() for line in content.splitlines() if len(line.strip())>30 and not line.lstrip().startswith(('<','[','!','|','#'))),'')
            deployment=next((line.strip() for line in content.splitlines() if re.search(r'requires |requires:|prerequisite:|依赖环境|运行环境',line,re.I)),'')
    except (ValueError,TypeError,AttributeError):
        pass
    return {'用途或原文节选':description[:250] or '未知','依赖声明':'、'.join(str(v) for v in deps)[:500] or '未知',
            '部署条件或环境声明':deployment[:250] or '未知'}

