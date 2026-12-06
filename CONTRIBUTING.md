# Contributing

Open an issue for a bug or a proposed feature. Explain the behavior you want to change and how to verify it. Use the [bug report template](.github/ISSUE_TEMPLATE/bug_report.md) or [feature request template](.github/ISSUE_TEMPLATE/feature_request.md). Send security reports through the [private reporting process](SECURITY.md).

## Checks for changes and CI

Run the syntax checks and unit suite locally before submitting a pull request. Use the same checks in CI. Keep Python changes compatible with Python 3.9 and run tests on that version when changing compatibility-sensitive code.

```sh
bash -n install.sh || exit
for script in bin/*; do
    case "$script" in
        bin/*.sh) bash -n "$script" || exit ;;
        bin/ork-*)
            case "$(head -n 1 "$script")" in
                *bash) bash -n "$script" || exit ;;
                *python3) python3 -c 'import ast, sys; p = sys.argv[1]; ast.parse(open(p, "rb").read(), filename=p)' "$script" || exit ;;
            esac
            ;;
        bin/*.py) python3 -c 'import ast, sys; p = sys.argv[1]; ast.parse(open(p, "rb").read(), filename=p)' "$script" || exit ;;
    esac
done
python3 -m unittest discover -s tests -q
```

Use the standard library's `unittest`. Use temporary `HOME` and `ORK_CONF` directories for CLI tests and stub external tools and providers. The tests should run without internet access or real credentials.

## Style

Keep changes focused. Follow the surrounding Bash and Python style, quote shell paths and arguments, and keep command help in sync with behavior. Write docs in plain English and copy command and flag spelling from the implementation. Include a regression test when fixing behavior that the existing tests miss.
