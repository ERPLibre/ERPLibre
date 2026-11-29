#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le réglage d'Odoo du moteur de déploiement local.

Ce que ces tests gardent :

- `compute` rend exactement les exemples chiffrés de la spécification :
  workers bornés par le CPU, la RAM ou le besoin, deux au moins, limites
  mémoire bornées par les valeurs d'Odoo ;
- `validate_free` refuse une saisie incohérente et complète une saisie
  partielle des défauts d'Odoo ;
- les canaux queue_job se normalisent comme queue_job les lit ;
- tailles et réglages se relisent : parse_size/format_size, to_dict/
  from_dict, options/cli_flags.
"""

import json
import unittest

from script.deploy_local import common, tuning
from script.deploy_local.tuning import (
    MIB,
    Questionnaire,
    QueueJobSettings,
    Tuning,
)


def _note_keys(result):
    return [note.key for note in result.notes]


class TestComputeWorkedExamples(unittest.TestCase):
    def test_four_cpu_eight_gib_sixty_users(self):
        result = tuning.compute(
            Questionnaire(
                concurrent_users=60,
                cpu_count=4,
                ram_mb=8192,
                db_on_same_host=True,
                heavy_ratio=0.2,
            )
        )
        self.assertEqual(result.workers, 7)
        self.assertEqual(result.max_cron_threads, 2)
        self.assertEqual(result.limit_memory_soft, 1024 * MIB)
        self.assertEqual(result.limit_memory_hard, 1280 * MIB)
        self.assertEqual(result.queue_job.channels, "root:4")
        self.assertEqual(result.limit_time_cpu, 60)
        self.assertEqual(result.limit_time_real, 120)
        self.assertEqual(result.limit_request, 65536)
        self.assertIn("Workers limited by CPU: {limit}", _note_keys(result))
        cpu_note = [n for n in result.notes if "CPU" in n.key][0]
        self.assertEqual(cpu_note.params["limit"], 9)

    def test_small_host_keeps_two_workers_with_a_warning(self):
        result = tuning.compute(
            Questionnaire(
                concurrent_users=5,
                cpu_count=2,
                ram_mb=2048,
                db_on_same_host=True,
            )
        )
        self.assertEqual(result.workers, 2)
        self.assertEqual(result.max_cron_threads, 1)
        self.assertEqual(result.limit_memory_soft, 1024 * MIB)
        self.assertEqual(result.limit_memory_hard, 1280 * MIB)
        self.assertEqual(result.queue_job.channels, "root:1")
        self.assertTrue(
            any(k.startswith("Host below") for k in _note_keys(result))
        )

    def test_remote_database_large_host(self):
        result = tuning.compute(
            Questionnaire(
                concurrent_users=30,
                cpu_count=8,
                ram_mb=32768,
                db_on_same_host=False,
            )
        )
        self.assertEqual(result.workers, 5)
        self.assertEqual(result.max_cron_threads, 1)
        self.assertEqual(result.limit_memory_soft, 2048 * MIB)
        self.assertEqual(result.limit_memory_hard, 2560 * MIB)
        self.assertEqual(result.queue_job.channels, "root:3")
        self.assertEqual(_note_keys(result), ["Users need {need} workers"])
        self.assertEqual(result.notes[0].params["need"], 5)


class TestComputeRules(unittest.TestCase):
    def test_ram_limit_note(self):
        # 16 CPU mais 4 Gio : la RAM borne avant le CPU.
        result = tuning.compute(
            Questionnaire(
                concurrent_users=200,
                cpu_count=16,
                ram_mb=4096,
                db_on_same_host=False,
            )
        )
        # available 3584 / 324.8 → 11 ; cron 2 → 9 workers.
        self.assertEqual(result.workers, 9)
        self.assertIn("Workers limited by RAM: {limit}", _note_keys(result))

    def test_other_instances_share_the_host(self):
        alone = tuning.compute(
            Questionnaire(concurrent_users=200, cpu_count=8, ram_mb=65536)
        )
        shared = tuning.compute(
            Questionnaire(
                concurrent_users=200,
                cpu_count=8,
                ram_mb=65536,
                other_instances=1,
            )
        )
        self.assertEqual(alone.workers, 15)  # 2*8+1 - 2
        self.assertEqual(shared.workers, 7)  # 2*4+1 - 2

    def test_long_requests_and_old_versions(self):
        result = tuning.compute(
            Questionnaire(long_requests=True, odoo_version="14.0")
        )
        self.assertEqual(
            (result.limit_time_cpu, result.limit_time_real), (600, 1200)
        )
        self.assertEqual(result.limit_request, 8192)
        self.assertEqual(
            tuning.compute(Questionnaire(odoo_version="17.0")).limit_request,
            65536,
        )

    def test_no_queue_job(self):
        result = tuning.compute(Questionnaire(queue_job=False))
        self.assertIsNone(result.queue_job)
        self.assertNotIn("--load=base,web,queue_job", result.cli_flags())

    def test_compute_never_sets_queue_job_host_or_port(self):
        result = tuning.compute(Questionnaire())
        self.assertIsNone(result.queue_job.host)
        self.assertIsNone(result.queue_job.port)
        self.assertIsNone(result.queue_job.scheme)

    def test_memory_hard_never_exceeds_cap(self):
        for ram in (1024, 4096, 16384, 262144):
            result = tuning.compute(Questionnaire(ram_mb=ram, cpu_count=64))
            self.assertLessEqual(result.limit_memory_hard, 2560 * MIB)
            self.assertLessEqual(
                result.limit_memory_soft, result.limit_memory_hard
            )
            self.assertGreaterEqual(result.workers, 2)

    def test_invalid_questionnaire(self):
        bad = [
            {"concurrent_users": 0},
            {"cpu_count": "deux"},
            {"ram_mb": -1},
            {"heavy_ratio": 1.5},
            {"heavy_ratio": True},
            {"other_instances": -1},
            {"odoo_version": "dernière"},
            {"db_on_same_host": "peut-être"},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                with self.assertRaises(common.ValidationError):
                    tuning.compute(Questionnaire(**fields))

    def test_questionnaire_from_dict_coerces_strings(self):
        q = Questionnaire.from_dict(
            {
                "concurrent_users": "12",
                "cpu_count": "4",
                "ram_mb": "8192",
                "db_on_same_host": "false",
                "heavy_ratio": "0.3",
                "inconnu": 1,
            }
        )
        self.assertEqual(q.concurrent_users, 12)
        self.assertFalse(q.db_on_same_host)
        self.assertAlmostEqual(q.heavy_ratio, 0.3)
        self.assertEqual(Questionnaire.from_dict(q.to_dict()), q)


class TestDefaultQueueJob(unittest.TestCase):
    def test_capacity_formula(self):
        expected = {0: 1, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 7: 4, 10: 5}
        for workers, capacity in expected.items():
            with self.subTest(workers=workers):
                self.assertEqual(
                    tuning.default_queue_job(workers).channels,
                    f"root:{capacity}",
                )


class TestValidateFree(unittest.TestCase):
    def test_defaults_fill_missing_keys(self):
        result = tuning.validate_free({}, "18.0")
        self.assertEqual(result.workers, 2)
        self.assertEqual(result.max_cron_threads, 2)
        self.assertEqual(result.limit_memory_soft, 2048 * MIB)
        self.assertEqual(result.limit_memory_hard, 2560 * MIB)
        self.assertEqual(result.limit_request, 65536)
        self.assertEqual(
            tuning.validate_free({"workers": ""}, "16.0").limit_request,
            8192,
        )

    def test_sizes_and_strings(self):
        result = tuning.validate_free(
            {
                "workers": "4",
                "limit_memory_soft": "1.5G",
                "limit_memory_hard": "2048M",
                "limit_time_cpu": 90,
                "limit_time_real": "180",
            }
        )
        self.assertEqual(result.workers, 4)
        self.assertEqual(result.limit_memory_soft, 1536 * MIB)
        self.assertEqual(result.limit_memory_hard, 2048 * MIB)
        self.assertEqual(result.limit_time_real, 180)

    def test_refusals(self):
        bad = [
            {"workers": -1},
            {"workers": 257},
            {"workers": "quatre"},
            {"workers": True},
            {"limit_memory_soft": "3G", "limit_memory_hard": "2G"},
            {"limit_time_cpu": 200, "limit_time_real": 100},
            {"limit_request": 0},
            {"limit_memory_soft": "beaucoup"},
            {"inconnu": 3},
        ]
        for values in bad:
            with self.subTest(values=values):
                with self.assertRaises(common.ValidationError):
                    tuning.validate_free(values)

    def test_warnings_are_notes(self):
        threaded = tuning.validate_free(
            {"workers": 0}, queue_job=QueueJobSettings()
        )
        self.assertEqual(len(threaded.notes), 1)
        self.assertIn("Threaded", threaded.notes[0].key)
        self.assertEqual(tuning.validate_free({"workers": 0}).notes, [])
        single = tuning.validate_free({"workers": 1})
        self.assertIn("longpolling", single.notes[0].key)

    def test_queue_job_is_validated(self):
        with self.assertRaises(common.ValidationError):
            tuning.validate_free(
                {}, queue_job=QueueJobSettings(channels="pas un canal!")
            )
        result = tuning.validate_free(
            {}, queue_job=QueueJobSettings(channels="root:2, envoi:1")
        )
        self.assertEqual(result.queue_job.channels, "root:2,root.envoi:1")


class TestChannels(unittest.TestCase):
    def test_normalisation(self):
        self.assertEqual(tuning.validate_channels("root:2"), "root:2")
        self.assertEqual(
            tuning.validate_channels("root:4,\n courriel : 2 "),
            "root:4,root.courriel:2",
        )
        self.assertEqual(
            tuning.validate_channels("root.a.b:1:throttle=2"),
            "root.a.b:1:throttle=2",
        )

    def test_refusals(self):
        for text in ("", " , ", "root", "root:x", "root:1;rm", "a b:1"):
            with self.subTest(text=text):
                with self.assertRaises(common.ValidationError):
                    tuning.validate_channels(text)


class TestQueueJobSettings(unittest.TestCase):
    def test_only_set_keys(self):
        qj = QueueJobSettings(channels="root:2").validate()
        self.assertEqual(qj.conf_section(), {"channels": "root:2"})
        self.assertEqual(qj.env(), {"ODOO_QUEUE_JOB_CHANNELS": "root:2"})

    def test_explicit_host_port_scheme(self):
        qj = QueueJobSettings(
            channels="root:1", host="203.0.113.10", port="8070", scheme="http"
        ).validate()
        self.assertEqual(qj.port, 8070)
        self.assertEqual(
            qj.conf_section(),
            {
                "channels": "root:1",
                "host": "203.0.113.10",
                "port": "8070",
                "scheme": "http",
            },
        )
        self.assertEqual(qj.env()["ODOO_QUEUE_JOB_PORT"], "8070")
        for host in ("localhost", "odoo.example.test", "2001:db8::10"):
            QueueJobSettings(host=host).validate()

    def test_refusals(self):
        bad = [
            {"host": "-o ProxyCommand"},
            {"host": "*.example.test"},
            {"port": 70000},
            {"scheme": "ftp"},
            {"channels": "root:1\nadmin_passwd = x"},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                with self.assertRaises(common.ValidationError):
                    QueueJobSettings(**fields).validate()

    def test_round_trip(self):
        qj = QueueJobSettings(channels="root:3", port=8070)
        self.assertEqual(QueueJobSettings.from_dict(qj.to_dict()), qj)


class TestTuningOutput(unittest.TestCase):
    def setUp(self):
        self.tuning = tuning.compute(
            Questionnaire(concurrent_users=60, cpu_count=4, ram_mb=8192)
        )

    def test_options(self):
        self.assertEqual(
            self.tuning.options(),
            {
                "workers": "7",
                "max_cron_threads": "2",
                "limit_memory_soft": str(1024 * MIB),
                "limit_memory_hard": str(1280 * MIB),
                "limit_time_cpu": "60",
                "limit_time_real": "120",
                "limit_request": "65536",
            },
        )
        self.assertNotIn("server_wide_modules", self.tuning.options())

    def test_cli_flags(self):
        self.assertEqual(
            self.tuning.cli_flags(),
            [
                "--workers=7",
                "--max-cron-threads=2",
                f"--limit-memory-soft={1024 * MIB}",
                f"--limit-memory-hard={1280 * MIB}",
                "--limit-time-cpu=60",
                "--limit-time-real=120",
                "--limit-request=65536",
                "--load=base,web,queue_job",
            ],
        )
        self.tuning.queue_job.enabled = False
        self.assertNotIn("--load=base,web,queue_job", self.tuning.cli_flags())

    def test_round_trip_through_json(self):
        data = json.loads(json.dumps(self.tuning.to_dict()))
        again = Tuning.from_dict(data)
        self.assertEqual(again, self.tuning)
        self.assertEqual(again.notes[0].key, self.tuning.notes[0].key)

    def test_from_dict_requires_every_option(self):
        data = self.tuning.to_dict()
        del data["workers"]
        with self.assertRaises(common.ValidationError):
            Tuning.from_dict(data)


class TestSizes(unittest.TestCase):
    def test_parse(self):
        cases = {
            "2G": 2 * 1024 * MIB,
            "2048M": 2048 * MIB,
            "1.5GiB": 1536 * MIB,
            "2147483648": 2147483648,
            "640 mb": 640 * MIB,
            "512k": 512 * 1024,
            " 1 T ": 1024 * 1024 * MIB,
            3: 3,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(tuning.parse_size(text), expected)

    def test_parse_refusals(self):
        for text in ("", "1.5", "-2G", "2X", "deux", None, True, -1):
            with self.subTest(text=text):
                with self.assertRaises(common.ValidationError):
                    tuning.parse_size(text)

    def test_format(self):
        self.assertEqual(tuning.format_size(2048 * MIB), "2.0 GiB")
        self.assertEqual(tuning.format_size(2560 * MIB), "2.5 GiB")
        self.assertEqual(tuning.format_size(1280 * MIB), "1280 MiB")
        self.assertEqual(tuning.format_size(640 * MIB), "640 MiB")
        self.assertEqual(tuning.format_size(512 * 1024), "512 KiB")
        self.assertEqual(tuning.format_size(7), "7 B")

    def test_format_reads_back(self):
        for nbytes in (640 * MIB, 2048 * MIB, 2560 * MIB, 1280 * MIB):
            text = tuning.format_size(nbytes).replace(" ", "")
            self.assertEqual(tuning.parse_size(text), nbytes)


class TestDefaults(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(tuning.defaults_for("18.0")["limit_request"], 65536)
        self.assertEqual(tuning.defaults_for("16.0")["limit_request"], 8192)
        self.assertEqual(tuning.defaults_for("12.0")["max_cron_threads"], 2)
        self.assertEqual(tuning.defaults_for("18.0")["workers"], 0)
        with self.assertRaises(common.ValidationError):
            tuning.defaults_for("x")


if __name__ == "__main__":
    unittest.main()
