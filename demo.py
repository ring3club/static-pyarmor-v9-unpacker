"""Local demo for functions, strings, references, and breakpoints."""

import time


def greet(name):
    message = "Hello " + name
    print(message)
    return message

def calculate(left, right):
    return left + right * 2

def main():
    for index in range(180):
        greet("PyToolbox")
        print("Result:", calculate(index, 3))
        time.sleep(1)


if __name__ == "__main__":
    main()
