<?php

declare(strict_types=1);

namespace Pract1;

use InvalidArgumentException;
use RuntimeException;

function summaryBefore(int $a, int $b): array {
  if($b<=0 || $a<0 || $a>$b){
    throw new InvalidArgumentException('Invalid delivery counts.');
  }
  $p=round($a/$b*100,2);
  return ['percent'=>$p,'targetMet'=>$p>=95.0];
}

final class DeliverySummary
{
    private const MINIMUM_DELIVERY_PERCENT = 95.0;

    public static function fromCounts(
        int $receivedCount,
        int $targetCount
    ): array {
        if (
            $targetCount <= 0
            || $receivedCount < 0
            || $receivedCount > $targetCount
        ) {
            throw new InvalidArgumentException(
                'Invalid delivery counts.'
            );
        }

        $deliveryPercent = round($receivedCount / $targetCount * 100, 2);

        return [
            'percent' => $deliveryPercent,
            'targetMet' => $deliveryPercent >= self::MINIMUM_DELIVERY_PERCENT,
        ];
    }
}

$examples = [
    [19, 20, ['percent' => 95.0, 'targetMet' => true]],
    [18, 20, ['percent' => 90.0, 'targetMet' => false]],
    [0, 5, ['percent' => 0.0, 'targetMet' => false]],
    [2, 3, ['percent' => 66.67, 'targetMet' => false]],
];

foreach ($examples as [$receivedCount, $targetCount, $expected]) {
    $before = summaryBefore($receivedCount, $targetCount);
    $after = DeliverySummary::fromCounts($receivedCount, $targetCount);

    if ($before !== $after || $after !== $expected) {
        throw new RuntimeException('Unexpected delivery summary.');
    }

    printf(
        "%d/%d -> %.2f%%, targetMet=%s\n",
        $receivedCount,
        $targetCount,
        $after['percent'],
        $after['targetMet'] ? 'true' : 'false'
    );
}

$invalidExamples = [[0, 0], [4, 3], [-1, 4]];
$calculators = [
    'Pract1\\summaryBefore',
    [DeliverySummary::class, 'fromCounts'],
];

foreach ($invalidExamples as [$receivedCount, $targetCount]) {
    foreach ($calculators as $calculate) {
        try {
            $calculate($receivedCount, $targetCount);
            throw new RuntimeException('Invalid counts were accepted.');
        } catch (InvalidArgumentException $exception) {
            if ($exception->getMessage() !== 'Invalid delivery counts.') {
                throw $exception;
            }
        }
    }

    printf(
        "%d/%d -> InvalidArgumentException in both versions\n",
        $receivedCount,
        $targetCount
    );
}

echo "OK: 7 cases\n";
