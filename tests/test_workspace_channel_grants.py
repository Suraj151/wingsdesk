"""One physical folder, independent grants on two channel links."""
from itertools import product
if __package__:
    from . import test_workspace_agent_view as fixture
else:
    import test_workspace_agent_view as fixture


class ChannelGrants(fixture.unittest.TestCase):
    setUp = fixture.AgentView.setUp

    def test_direct_and_delegated_read_grants_are_local_to_each_link(self):
        g = self.g
        config = {"server": {"data_dir": str(self.data)}}
        beta = fixture.workspaces.local(config, "beta", "shop")[0]["link_id"]
        self.assertNotEqual(beta, self.link)
        fixture.workspaces.link(self.data, beta, self.root)
        (self.root / "app.py").write_text("staged line\n")
        fixture.git(self.root, "add", "app.py")
        (self.root / "app.py").write_text("line one\n")
        links = [self.link, beta]
        operations = {
            "read": lambda k, m, p: g.read(k, m, "app.py", p),
            "find": lambda k, m, p: g.find(k, m, "app", p),
            "search": lambda k, m, p: g.search(k, m, "line", limit=p),
            "versions": lambda k, m, p: g.kept(k, m, "app.py", "", p),
            "changes": lambda k, m, p: g.changed_files(k, m, "", p),
        }
        for side in fixture.SIDES:
            operations[side] = lambda k, m, p, side=side: g.compare(k, m, "app.py", side, p)
        for bits in product([False, True], repeat=4):
            rights = dict(zip(product(links, ["ben", "carol"]), bits))
            for (link, who), allow in rights.items():
                if allow:
                    g.grant(link, who, dict(read=True, review="before"))
                else:
                    g.revoke(link, who)
            for link, actor, delegated in product(links, ["ben", "carol"], [False, True]):
                other = "ben" if actor == "carol" else "carol"
                limit = ((other,), ()) if delegated else ((), ())
                allowed = rights[link, actor] and (not delegated or rights[link, other])
                for name, run in operations.items():
                    with self.subTest(bits=bits, channel=links.index(link), actor=actor, delegated=delegated, op=name):
                        if allowed:
                            self.assertIsNotNone(run(link, actor, limit))
                        else:
                            with self.assertRaises(fixture.ChangesError) as refused:
                                run(link, actor, limit)
                            self.assertEqual(refused.exception.status, 403)
