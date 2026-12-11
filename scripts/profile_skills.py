"""Skill bundles for current routing and read-only comparison of frozen runs."""
PROFILE_SKILLS = {
    'qa-test-data-builder': '.gigacode/skills/qa-test-data/SKILL.md',
    'qa-stub-builder': '.gigacode/skills/sbermock-stubs/SKILL.md',
}


def profile_skills_for_version(version):
    skills = dict(PROFILE_SKILLS)
    if tuple(map(int, version.split('.'))) < (2, 3, 31):
        # Snapshot key only: never load or recreate the retired skill.
        skills['qa-stub-builder'] = '.gigacode/skills/qa-stub-contract/SKILL.md'
    return skills


def candidate_documents(role, version):
    """Keep old A/B snapshots readable when a candidate gains references."""
    if role not in PROFILE_SKILLS:
        return ()
    paths = (profile_skills_for_version(version)[role],)
    if role == 'qa-test-data-builder' and tuple(map(int, version.split('.'))) >= (2, 3, 30):
        paths += ('.gigacode/skills/qa-test-data/references/workflow.md',)
    if role == 'qa-stub-builder' and tuple(map(int, version.split('.'))) >= (2, 3, 31):
        paths += tuple('.gigacode/skills/sbermock-stubs/references/' + name + '.md'
                       for name in ('project-profile', 'rest', 'kafka', 'operations'))
    return paths
