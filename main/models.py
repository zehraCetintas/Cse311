from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator, MaxValueValidator


# 1. Custom User Model & Roles
class User(AbstractUser):
    class Role(models.TextChoices):
        HEAD_OF_FACULTY = 'HEAD', 'Head of Faculty / Department Head'
        INSTRUCTOR = 'INSTRUCTOR', 'Course Instructor'
        STUDENT = 'STUDENT', 'Student'

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.INSTRUCTOR
    )
    profile_picture = models.ImageField(
        upload_to="profile_pics/",
        blank=True,
        null=True,
    )

    def is_head(self):
        return self.is_superuser or self.role == self.Role.HEAD_OF_FACULTY

    def is_instructor(self):
        return not self.is_superuser and self.role == self.Role.INSTRUCTOR

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = self.Role.HEAD_OF_FACULTY
        super().save(*args, **kwargs)


# 2. Program Outcomes (Department-level outcomes: PO1 ... PO11)
class ProgramOutcome(models.Model):
    code = models.CharField(max_length=10, unique=True)  # e.g., PO1, PO2
    title = models.CharField(max_length=255)
    description = models.TextField()

    def __str__(self):
        return f"{self.code} - {self.title}"


# 3. Courses
class Course(models.Model):
    code = models.CharField(max_length=20, unique=True)  # e.g., CSE 311
    title = models.CharField(max_length=255)            # e.g., Software
    instructor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_courses'
    )
    syllabus_url = models.URLField(blank=True, null=True)

    def __str__(self):
        return f"{self.code}: {self.title}"


# 4. Learning Outcomes (Course-level outcomes: LO1, LO2...)
class LearningOutcome(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='learning_outcomes')
    code = models.CharField(max_length=20)  # e.g., LO1, LO2
    description = models.TextField()

    class Meta:
        indexes = [
            models.Index(fields=['course', 'code'], name='lo_course_code_idx'),
        ]

    def __str__(self):
        return f"{self.course.code} - {self.code}"


# 5. Assessments (Midterm, Project, Final...)
class Assessment(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='assessments')
    name = models.CharField(max_length=100)  # e.g., Midterm, Project
    weight = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)],
        help_text="Weight percentage within the course (0-100)"
    )

    def __str__(self):
        return f"{self.course.code} - {self.name} (%{self.weight})"


# 6. Mappings & Weights
# Assessment -> Learning Outcome Mapping (e.g., Midterm -> LO1 60%, LO2 40%)
class AssessmentToLO(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='lo_mappings')
    learning_outcome = models.ForeignKey(LearningOutcome, on_delete=models.CASCADE, related_name='assessment_mappings')
    weight = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)],
        help_text="Contribution percentage to the learning outcome (0-100)"
    )

    class Meta:
        unique_together = ('assessment', 'learning_outcome')

    def __str__(self):
        return f"{self.assessment} -> {self.learning_outcome.code} (%{self.weight})"


# Learning Outcome -> Program Outcome Mapping (Percentage-based: 0-100%)
class LOToPO(models.Model):
    learning_outcome = models.ForeignKey(LearningOutcome, on_delete=models.CASCADE, related_name='po_mappings')
    program_outcome = models.ForeignKey(ProgramOutcome, on_delete=models.CASCADE, related_name='lo_mappings')
    weight = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)],
        help_text="Contribution percentage to the program outcome (0-100)"
    )

    class Meta:
        unique_together = ('learning_outcome', 'program_outcome')

    def __str__(self):
        return f"{self.learning_outcome} -> {self.program_outcome.code} (%{self.weight})"


# 7. Students & Grades
class Student(models.Model):
    student_number = models.CharField(max_length=50, unique=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    faculty = models.CharField(max_length=255, blank=True, default="Engineering")
    department = models.CharField(max_length=255, blank=True, default="Computer Engineering")
    profile_picture = models.ImageField(
        upload_to='profile_pics/',
        blank=True,
        null=True,
    )
    enrolled_courses = models.ManyToManyField(
        Course,
        blank=True,
        related_name='enrolled_students',
    )
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='student_profile'
    )

    def __str__(self):
        return f"{self.student_number} - {self.first_name} {self.last_name}"


class StudentGrade(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='grades')
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name='student_grades')
    score = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(100.0)]
    )

    class Meta:
        unique_together = ('student', 'assessment')

    def __str__(self):
        return f"{self.student} - {self.assessment.name}: {self.score}"


# 8. Precomputed PO scores (summary table, works like a materialized view)
class StudentPOScore(models.Model):
    """A student's PO score from one course, plus the weight it carries
    when the course scores are combined into the overall PO score."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='po_scores')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='student_po_scores')
    program_outcome = models.ForeignKey(ProgramOutcome, on_delete=models.CASCADE, related_name='student_scores')
    score = models.FloatField()
    weight = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['student', 'course', 'program_outcome'],
                name='unique_student_course_po_score',
            ),
        ]
        indexes = [
            models.Index(fields=['course', 'program_outcome'], name='po_score_course_po_idx'),
        ]

    def __str__(self):
        return f"{self.student} - {self.course.code} - {self.program_outcome.code}: {self.score}"


class CourseScoreState(models.Model):
    """Tracks whether a course's rows in StudentPOScore are up to date.
    version goes up on every change; the rows are fresh when
    refreshed_version == version."""
    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name='score_state')
    version = models.PositiveIntegerField(default=1)
    refreshed_version = models.PositiveIntegerField(default=0)
    refreshed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.course.code}: v{self.version} (refreshed v{self.refreshed_version})"
