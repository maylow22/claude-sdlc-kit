"""`python3 unittest_junit.py <the arguments of python3 -m unittest>`, with a JUnit XML report.

The report goes to the file in SDLC_REPORT. It is started by the Python of the project under test.
"""
import os
import sys
import unittest
import xml.etree.ElementTree as ET


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rows = {}  # one row for each test, its worst result

    def row(self, test, tag=None, kind="", text=""):
        test = getattr(test, "test_case", test)  # a failed subTest speaks for its test
        name = getattr(test, "_testMethodName", None) or str(test)
        key = (type(test).__module__ + "." + type(test).__qualname__, name)
        if tag != "skipped" or key not in self.rows:
            self.rows[key] = (tag, kind, text) if tag else self.rows.get(key, (None, "", ""))

    def problem(self, test, error, tag):
        self.row(test, tag, error[0].__name__, f"{error[1]}\n{self._exc_info_to_string(error, test)}")

    def addSuccess(self, test):
        super().addSuccess(test)
        self.row(test)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.problem(test, err, "failure")

    def addError(self, test, err):
        super().addError(test, err)
        self.problem(test, err, "error")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.problem(test, err, "failure" if issubclass(err[0], test.failureException)
                         else "error")

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.row(test, "skipped", "", reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.row(test, "skipped", "", "expected failure")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.row(test, "failure", "UnexpectedSuccess", "unexpected success")

    def write(self, target):
        suite = ET.Element("testsuite", name="unittest", tests=str(len(self.rows)))
        for (place, name), (tag, kind, text) in self.rows.items():
            case = ET.SubElement(suite, "testcase", classname=place, name=name)
            if tag:
                clean = "".join(c for c in text if c >= " " or c in "\n\t")
                node = ET.SubElement(case, tag, type=kind, message=clean.partition("\n")[0])
                node.text = clean
        ET.ElementTree(suite).write(target, encoding="utf-8", xml_declaration=True)


class Runner(unittest.TextTestRunner):
    resultclass = Result

    def run(self, test):
        result = super().run(test)
        result.write(os.environ["SDLC_REPORT"])
        return result


if __name__ == "__main__":
    sys.path[0] = os.getcwd()  # as `python3 -m unittest` has it
    unittest.main(module=None, testRunner=Runner)
