"""The console's security checks (build plan part 2): three deterministic readers of one commit, and no model.

- `credentials`: the live-format key rules and the masks. `secrets` and `agentcfg` read them here, and so do the code scan
  and the service's masks.
- `secrets`: live-format credentials anywhere in the tree, by `credentials`' rules, unchanged.
- `deps`: dependencies with known vulnerabilities, read from lockfiles by osv-scanner against a local copy of the OSV
  database, so a repository's dependency list never leaves the box.
- `agentcfg`: agent and CI configuration settings that widen what an agent may do.
- `fetch` gets one commit without its files over 1 MB.

EVERY CHOICE HERE WAS MEASURED BEFORE IT WAS WRITTEN, on 226 repositories and pre-registered rules:
- the dependency list comes from lockfiles, not GitHub's SBOM, which answered 404 for 48 of 192 repositories (D0);
- the credential rules fired on none of 217 whole trees (D1);
- the report keeps every vulnerable package and shows the heaviest first (D2);
- the fetch leaves the large files out and reads the same as a full clone, 183 of 183 (D4b);
- `agentcfg` holds the ten checks that kept their false alarms at or under 10% under two blind judges (D3).
"""
